use object::{
    Endianness, Object, ObjectKind, macho,
    read::macho::{LoadCommandVariant, Segment},
};
use unicorn_engine::{
    RegisterARM64, Unicorn,
    unicorn_const::{Arch, Mode, Prot},
};

use crate::{
    PAGE_SIZE,
    inspect::{MachOError, arm64_image},
    unicorn_error,
};

const STACK_ADDRESS: u64 = 0x7fff_0000_0000;
const STACK_SIZE: u64 = 64 * 1024;
const RETURN_ADDRESS: u64 = STACK_ADDRESS - PAGE_SIZE;
const MAX_IMAGE_SIZE: u64 = 256 * 1024 * 1024;
const INSTRUCTION_LIMIT: usize = 100_000;

pub fn run(bytes: &[u8]) -> Result<u8, MachOError> {
    let (image, _) = arm64_image(bytes)?;
    let endian = image.endian();
    if image.kind() != ObjectKind::Executable
        || image.macho_header().cpusubtype.get(endian).id() == macho::CPU_SUBTYPE_ARM64E
    {
        return Err("expected an ARM64 (non-arm64e) Mach-O executable".into());
    }

    let mut commands = image.macho_load_commands()?;
    let mut segments = Vec::new();
    let mut text = None;
    let mut entry = None;
    while let Some(command) = commands.next()? {
        match command.variant()? {
            LoadCommandVariant::Segment64(segment, _) if segment.name() != b"__PAGEZERO" => {
                if segment.name() == b"__TEXT" && text.replace(segment).is_some() {
                    return Err("multiple __TEXT segments".into());
                }
                segments.push(segment);
            }
            LoadCommandVariant::EntryPoint(main) => {
                if entry.replace(main.entryoff.get(endian)).is_some() {
                    return Err("multiple LC_MAIN commands".into());
                }
                if main.stacksize.get(endian) > STACK_SIZE {
                    return Err("LC_MAIN requests a larger stack than supported".into());
                }
            }
            LoadCommandVariant::LinkeditData(_)
                if command.cmd() == macho::LC_DYLD_CHAINED_FIXUPS =>
            {
                return Err("chained fixups are not supported by run".into());
            }
            LoadCommandVariant::DyldInfo(info)
                if info.rebase_size.get(endian) != 0
                    || info.bind_size.get(endian) != 0
                    || info.weak_bind_size.get(endian) != 0
                    || info.lazy_bind_size.get(endian) != 0 =>
            {
                return Err("dyld rebases and symbol bindings are not supported by run".into());
            }
            LoadCommandVariant::Dylib(library)
                if command.string(endian, library.dylib.name)? != b"/usr/lib/libSystem.B.dylib" =>
            {
                return Err("additional dynamic libraries are not supported by run".into());
            }
            LoadCommandVariant::Routines64(_) | LoadCommandVariant::EncryptionInfo64(_) => {
                return Err("routines or encryption load commands are not supported by run".into());
            }
            _ => {}
        }
    }
    if image.imports()?.next().is_some() {
        return Err("imported symbols are not supported by run".into());
    }

    let text = text.ok_or("missing __TEXT segment")?;
    let entry = entry.ok_or("missing LC_MAIN")?;
    let relative_entry = entry
        .checked_sub(text.fileoff.get(endian))
        .filter(|offset| offset.is_multiple_of(4) && *offset < text.filesize.get(endian))
        .ok_or("LC_MAIN is outside the file-backed __TEXT segment or misaligned")?;
    if !text.initprot.get(endian).contains(macho::VM_PROT_EXECUTE) {
        return Err("__TEXT has no execute permission".into());
    }
    let pc = text
        .vmaddr
        .get(endian)
        .checked_add(relative_entry)
        .ok_or("LC_MAIN virtual address overflows")?;

    let mut cpu = Unicorn::new(Arch::ARM64, Mode::LITTLE_ENDIAN).map_err(unicorn_error)?;
    let mut mapped_bytes = 0_u64;
    for segment in segments {
        let size = segment.vmsize.get(endian);
        let page_span = size
            .checked_next_multiple_of(PAGE_SIZE)
            .ok_or("segment size overflows")?;
        mapped_bytes = mapped_bytes
            .checked_add(page_span)
            .filter(|total| *total <= MAX_IMAGE_SIZE)
            .ok_or("Mach-O exceeds the mapped image size limit")?;
        map_segment(&mut cpu, segment, endian, image.data(), page_span)?;
    }

    cpu.mem_map(STACK_ADDRESS, STACK_SIZE, Prot::READ | Prot::WRITE)
        .map_err(unicorn_error)?;
    cpu.mem_map(RETURN_ADDRESS, PAGE_SIZE, Prot::READ | Prot::EXEC)
        .map_err(unicorn_error)?;
    let sp = STACK_ADDRESS + STACK_SIZE - 32;
    cpu.reg_write(RegisterARM64::SP, sp)
        .map_err(unicorn_error)?;
    // Empty argc, argv, envp and apple vectors for the isolated entry point.
    for (register, value) in [
        (RegisterARM64::X0, 0),
        (RegisterARM64::X1, sp + 8),
        (RegisterARM64::X2, sp + 16),
        (RegisterARM64::X3, sp + 24),
        (RegisterARM64::LR, RETURN_ADDRESS),
    ] {
        cpu.reg_write(register, value).map_err(unicorn_error)?;
    }
    cpu.emu_start(pc, RETURN_ADDRESS, 0, INSTRUCTION_LIMIT)
        .map_err(unicorn_error)?;
    if cpu.reg_read(RegisterARM64::PC).map_err(unicorn_error)? != RETURN_ADDRESS {
        return Err("LC_MAIN did not return within the instruction limit".into());
    }
    Ok(cpu.reg_read(RegisterARM64::X0).map_err(unicorn_error)? as u8)
}

fn map_segment(
    cpu: &mut Unicorn<'_, ()>,
    segment: &macho::SegmentCommand64<Endianness>,
    endian: Endianness,
    bytes: &[u8],
    page_span: u64,
) -> Result<(), MachOError> {
    let address = segment.vmaddr.get(endian);
    let file_size = segment.filesize.get(endian);
    if file_size > segment.vmsize.get(endian)
        || !address.is_multiple_of(PAGE_SIZE)
        || address.checked_add(page_span).is_none()
    {
        return Err("invalid Mach-O segment range".into());
    }
    if page_span == 0 {
        return Ok(());
    }
    cpu.mem_map(address, page_span, Prot::READ | Prot::WRITE)
        .map_err(unicorn_error)?;
    if file_size != 0 {
        let data = segment
            .data(endian, bytes)
            .map_err(|()| "segment data is outside the Mach-O file")?;
        cpu.mem_write(address, data).map_err(unicorn_error)?;
    }

    let flags = segment.initprot.get(endian);
    let mut protection = Prot::NONE;
    for (flag, permission) in [
        (macho::VM_PROT_READ, Prot::READ),
        (macho::VM_PROT_WRITE, Prot::WRITE),
        (macho::VM_PROT_EXECUTE, Prot::EXEC),
    ] {
        if flags.contains(flag) {
            protection |= permission;
        }
    }
    cpu.mem_protect(address, page_span, protection)
        .map_err(unicorn_error)?;
    Ok(())
}
