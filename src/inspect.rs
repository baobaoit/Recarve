use object::{
    NameOrOrdinal, Object, macho,
    read::{
        FileKind,
        macho::{FatArch, LoadCommandVariant, MachOFatFile32, MachOFatFile64, MachOFile64},
    },
};

pub(crate) type MachOError = Box<dyn std::error::Error>;

pub(crate) fn arm64_image(bytes: &[u8]) -> Result<(MachOFile64<'_>, &'static str), MachOError> {
    let (slice, container) = match FileKind::parse(bytes)? {
        FileKind::MachO64 => (bytes, "thin"),
        FileKind::MachOFat32 => (
            arm64_slice(MachOFatFile32::parse(bytes)?.arches(), bytes)?,
            "universal",
        ),
        FileKind::MachOFat64 => (
            arm64_slice(MachOFatFile64::parse(bytes)?.arches(), bytes)?,
            "universal",
        ),
        _ => return Err("expected a 64-bit or Universal Mach-O file".into()),
    };

    let image = MachOFile64::<object::Endianness>::parse(slice)?;
    if image.macho_header().cputype.get(image.endian()) != macho::CPU_TYPE_ARM64
        || !image.is_little_endian()
    {
        return Err("expected a little-endian ARM64 Mach-O slice".into());
    }
    Ok((image, container))
}

pub fn describe(bytes: &[u8]) -> Result<String, MachOError> {
    let (image, container) = arm64_image(bytes)?;
    let endian = image.endian();
    let header = image.macho_header();
    let architecture = if header.cpusubtype.get(endian).id() == macho::CPU_SUBTYPE_ARM64E {
        "arm64e"
    } else {
        "arm64"
    };
    let mut lines = vec![
        format!("format Mach-O 64-bit ({container})"),
        format!("architecture {architecture}"),
        format!("kind {:?}", image.kind()),
    ];
    let mut commands = image.macho_load_commands()?;
    while let Some(command) = commands.next()? {
        let line = match command.variant()? {
            LoadCommandVariant::Segment64(segment, _) => {
                let name = String::from_utf8_lossy(
                    segment
                        .segname
                        .split(|byte| *byte == 0)
                        .next()
                        .unwrap_or_default(),
                );
                format!(
                    "segment {name} vmaddr={:#018x} vmsize={:#018x} fileoff={} filesize={} maxprot={:#010x} initprot={:#010x}",
                    segment.vmaddr.get(endian),
                    segment.vmsize.get(endian),
                    segment.fileoff.get(endian),
                    segment.filesize.get(endian),
                    segment.maxprot.get(endian),
                    segment.initprot.get(endian),
                )
            }
            LoadCommandVariant::EntryPoint(entry) => format!(
                "LC_MAIN entryoff={} stacksize={}",
                entry.entryoff.get(endian),
                entry.stacksize.get(endian),
            ),
            LoadCommandVariant::LoadDylinker(loader) => format!(
                "LC_LOAD_DYLINKER {}",
                String::from_utf8_lossy(command.string(endian, loader.name)?),
            ),
            LoadCommandVariant::Dylib(library) => {
                let kind = match command.cmd() {
                    macho::LC_LOAD_WEAK_DYLIB => "LC_LOAD_WEAK_DYLIB",
                    macho::LC_REEXPORT_DYLIB => "LC_REEXPORT_DYLIB",
                    macho::LC_LAZY_LOAD_DYLIB => "LC_LAZY_LOAD_DYLIB",
                    macho::LC_LOAD_UPWARD_DYLIB => "LC_LOAD_UPWARD_DYLIB",
                    _ => "LC_LOAD_DYLIB",
                };
                let name = command.string(endian, library.dylib.name)?;
                format!("{kind} {}", String::from_utf8_lossy(name))
            }
            LoadCommandVariant::LinkeditData(data)
                if command.cmd() == macho::LC_DYLD_CHAINED_FIXUPS =>
            {
                format!(
                    "LC_DYLD_CHAINED_FIXUPS dataoff={} datasize={}",
                    data.dataoff.get(endian),
                    data.datasize.get(endian),
                )
            }
            LoadCommandVariant::DyldInfo(info) => format!(
                "{} rebase_size={} bind_size={} weak_bind_size={} lazy_bind_size={}",
                if command.cmd() == macho::LC_DYLD_INFO_ONLY {
                    "LC_DYLD_INFO_ONLY"
                } else {
                    "LC_DYLD_INFO"
                },
                info.rebase_size.get(endian),
                info.bind_size.get(endian),
                info.weak_bind_size.get(endian),
                info.lazy_bind_size.get(endian),
            ),
            _ => continue,
        };
        lines.push(line);
    }
    Ok(lines.join("\n"))
}

pub fn imports(bytes: &[u8]) -> Result<String, MachOError> {
    let (image, _) = arm64_image(bytes)?;
    let mut lines = Vec::new();
    for import in image.imports()? {
        let import = import?;
        let name = match import.name() {
            NameOrOrdinal::Name(name) => String::from_utf8_lossy(name).into_owned(),
            NameOrOrdinal::Ordinal(ordinal) => format!("#{ordinal}"),
        };
        let library = String::from_utf8_lossy(import.library());
        lines.push(format!("{name}\t{library}"));
    }
    Ok(lines.join("\n"))
}

fn arm64_slice<'a>(arches: &[impl FatArch], bytes: &'a [u8]) -> Result<&'a [u8], MachOError> {
    let arch = arches
        .iter()
        .filter(|arch| arch.cputype() == macho::CPU_TYPE_ARM64)
        .min_by_key(|arch| arch.cpusubtype().id() == macho::CPU_SUBTYPE_ARM64E)
        .ok_or("Universal Mach-O file has no ARM64 slice")?;
    Ok(arch.data(bytes)?)
}
