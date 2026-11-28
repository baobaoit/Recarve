use object::{
    Endianness, NameOrOrdinal, Object, ObjectKind, macho,
    read::macho::{DyldChainedFixups, Fixup, LoadCommandVariant, Segment},
};
use unicorn_engine::{
    RegisterARM64, Unicorn,
    unicorn_const::{Arch, Mode, Prot},
};

use crate::{
    PAGE_SIZE,
    inspect::{MachOError, arm64_image},
    libsystem::{self, LIBSYSTEM_PATH, WRITE_ADDRESS},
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
    let mut dyld_info = None;
    let mut chained_fixups = None;
    let mut dylib_count = 0;
    while let Some(command) = commands.next()? {
        match command.variant()? {
            LoadCommandVariant::Segment64(segment, _) => {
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
            LoadCommandVariant::LinkeditData(data)
                if command.cmd() == macho::LC_DYLD_CHAINED_FIXUPS =>
            {
                if chained_fixups
                    .replace(data.chained_fixups(endian, image.data())?)
                    .is_some()
                {
                    return Err("multiple chained fixups commands".into());
                }
            }
            LoadCommandVariant::DyldInfo(info) => {
                if dyld_info.replace(info).is_some() {
                    return Err("multiple dyld info commands".into());
                }
                if info.rebase_size.get(endian) != 0
                    || info.weak_bind_size.get(endian) != 0
                    || info.lazy_bind_size.get(endian) != 0
                {
                    return Err(
                        "dyld rebases and weak or lazy binds are not supported by run".into(),
                    );
                }
            }
            LoadCommandVariant::Dylib(library) => {
                if command.string(endian, library.dylib.name)? != LIBSYSTEM_PATH {
                    return Err("additional dynamic libraries are not supported by run".into());
                }
                dylib_count += 1;
            }
            LoadCommandVariant::Routines64(_) | LoadCommandVariant::EncryptionInfo64(_) => {
                return Err("routines or encryption load commands are not supported by run".into());
            }
            _ => {}
        }
    }
    for import in image.imports()? {
        let import = import?;
        let NameOrOrdinal::Name(name) = import.name() else {
            return Err("ordinal-only imports are not supported by run".into());
        };
        if name != b"_write" || import.library() != LIBSYSTEM_PATH {
            return Err(format!(
                "unsupported import {} from {}",
                String::from_utf8_lossy(name),
                String::from_utf8_lossy(import.library()),
            )
            .into());
        }
        if chained_fixups.is_none() && dyld_info.is_none_or(|info| info.bind_size.get(endian) == 0)
        {
            return Err("imported _write has no binding information".into());
        }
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

    let mut cpu = Unicorn::new_with_data(Arch::ARM64, Mode::LITTLE_ENDIAN, None::<String>)
        .map_err(unicorn_error)?;
    let mut mapped_bytes = 0_u64;
    for &segment in &segments {
        if segment.name() == b"__PAGEZERO" {
            continue;
        }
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
    if let Some(info) = dyld_info {
        let mut binds = info.binds(endian, image.data(), 8)?;
        if let Some(first_bind) = binds.next()? {
            if chained_fixups.is_some() {
                return Err("mixed legacy and chained binds are not supported".into());
            }
            libsystem::install(&mut cpu)?;
            let mut next = Some(first_bind);
            while let Some(bind) = next {
                if bind.symbol != b"_write"
                    || bind.kind != macho::BIND_TYPE_POINTER
                    || bind.addend != 0
                    || !bind.dylib.index().is_some_and(|index| index <= dylib_count)
                {
                    return Err(format!(
                        "unsupported eager bind for {}",
                        String::from_utf8_lossy(bind.symbol)
                    )
                    .into());
                }
                let segment = segments
                    .get(usize::from(bind.segment_index))
                    .filter(|segment| segment.name() != b"__PAGEZERO")
                    .ok_or("bind refers to an invalid Mach-O segment")?;
                let last = bind
                    .segment_offset
                    .checked_add(8)
                    .ok_or("bind offset overflows")?;
                if last > segment.vmsize.get(endian) {
                    return Err("bind slot is outside its Mach-O segment".into());
                }
                let address = segment.vmaddr.get(endian) + bind.segment_offset;
                cpu.mem_write(address, &WRITE_ADDRESS.to_le_bytes())
                    .map_err(unicorn_error)?;
                next = binds.next()?;
            }
        }
    }
    if let Some(fixups) = chained_fixups {
        apply_chained_fixups(
            &mut cpu,
            fixups,
            &segments,
            text.vmaddr.get(endian),
            dylib_count,
            endian,
            image.data(),
        )?;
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
    let outcome = cpu.emu_start(pc, RETURN_ADDRESS, 0, INSTRUCTION_LIMIT);
    if let Some(error) = cpu.get_data_mut().take() {
        return Err(error.into());
    }
    outcome.map_err(unicorn_error)?;
    if cpu.reg_read(RegisterARM64::PC).map_err(unicorn_error)? != RETURN_ADDRESS {
        return Err("LC_MAIN did not return within the instruction limit".into());
    }
    Ok(cpu.reg_read(RegisterARM64::X0).map_err(unicorn_error)? as u8)
}

fn apply_chained_fixups(
    cpu: &mut Unicorn<'_, Option<String>>,
    fixups: DyldChainedFixups<'_, Endianness>,
    segments: &[&macho::SegmentCommand64<Endianness>],
    image_base: u64,
    dylib_count: u32,
    endian: Endianness,
    bytes: &[u8],
) -> Result<(), MachOError> {
    let imports = fixups.imports(endian)?.collect::<Result<Vec<_>, _>>()?;
    let mut bridge_installed = false;
    for chain in fixups.segments(endian)? {
        let chain = chain?;
        let header = chain.header();
        if header.pointer_format.get(endian) != macho::DYLD_CHAINED_PTR_64_OFFSET {
            return Err(format!(
                "unsupported chained pointer format {:?}",
                header.pointer_format.get(endian)
            )
            .into());
        }
        if !matches!(header.page_size.get(endian), 0x1000 | 0x4000) {
            return Err("invalid chained fixup page size".into());
        }
        let segment = segments
            .get(chain.index() as usize)
            .filter(|segment| segment.name() != b"__PAGEZERO")
            .ok_or("chained fixups refer to an invalid Mach-O segment")?;
        let address = segment.vmaddr.get(endian);
        if address.checked_sub(image_base) != Some(header.segment_offset.get(endian)) {
            return Err("chained fixups segment offset does not match its Mach-O segment".into());
        }
        let data = segment
            .data(endian, bytes)
            .map_err(|()| "invalid fixup segment data")?;
        for fixup in chain.fixups(endian, image_base, data) {
            let (offset, fixup) = fixup?;
            let pointer = match fixup {
                Fixup::Rebase(rebase) if rebase.auth.is_none() => image_base
                    .checked_add(rebase.target_offset)
                    .ok_or("chained rebase address overflows")?,
                Fixup::Bind(bind) if bind.auth.is_none() && bind.addend == 0 => {
                    let import = imports
                        .get(bind.ordinal as usize)
                        .ok_or("invalid chained import ordinal")?;
                    if import.name != b"_write"
                        || import.weak_import
                        || import.addend != 0
                        || !import
                            .dylib
                            .index()
                            .is_some_and(|index| index <= dylib_count)
                    {
                        return Err(format!(
                            "unsupported chained import {}",
                            String::from_utf8_lossy(import.name),
                        )
                        .into());
                    }
                    if !bridge_installed {
                        libsystem::install(cpu)?;
                        bridge_installed = true;
                    }
                    WRITE_ADDRESS
                }
                _ => return Err("unsupported chained fixup".into()),
            };
            cpu.mem_write(address + offset, &pointer.to_le_bytes())
                .map_err(unicorn_error)?;
        }
    }
    Ok(())
}

fn map_segment(
    cpu: &mut Unicorn<'_, Option<String>>,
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
