use std::{env, ffi::OsStr, fs, process::ExitCode};

macro_rules! diagnostic_scope {
    ($operation:literal, $scope:literal) => {
        #[cfg(feature = "runtime-diagnostics")]
        let _diagnostic_scope = crate::diagnostics::enter($operation, $scope);
    };
}

#[cfg(feature = "runtime-diagnostics")]
mod diagnostics;
mod environment;
mod errno;
mod executable;
mod files;
mod format;
mod heap;
mod inspect;
mod libsystem;
mod locale;
mod math;
mod memory;
mod number;
mod path;
mod process;
mod threads;
mod time;

use object::{Architecture, BinaryFormat, Object, ObjectKind, ObjectSection};
use unicorn_engine::{
    RegisterARM64, Unicorn,
    unicorn_const::{Arch, Mode, Prot},
};

const CODE_ADDRESS: u64 = 0x1000;
const PAGE_SIZE: u64 = 0x1000;
const RETURN_ADDRESS: u64 = CODE_ADDRESS + PAGE_SIZE - 4;
const INSTRUCTION_LIMIT: usize = 1024;

fn main() -> ExitCode {
    match run() {
        Ok(status) => status,
        Err(error) => {
            eprintln!("recarve: {error}");
            ExitCode::FAILURE
        }
    }
}

fn run() -> Result<ExitCode, String> {
    let mut args = env::args_os().skip(1);
    let Some(path) = args.next() else {
        return Err(concat!(
            "usage: recarve inspect [--imports] <mach-o-file>\n",
            "       recarve run <arm64-mach-o-executable> [arguments...]\n",
            "       recarve <arm64-mach-o-object> <u64-argument>"
        )
        .into());
    };
    if path == "inspect" {
        let first = args
            .next()
            .ok_or("usage: recarve inspect [--imports] <mach-o-file>")?;
        let imports_only = first == "--imports";
        let path = if imports_only {
            args.next()
                .ok_or("inspect --imports expects one Mach-O file")?
        } else {
            first
        };
        if args.next().is_some() {
            return Err("inspect expects one Mach-O file".into());
        }
        let bytes = read_file(&path)?;
        let output = if imports_only {
            inspect::imports(&bytes)
        } else {
            inspect::describe(&bytes)
        }
        .map_err(|error| format!("{path:?}: {error}"))?;
        println!("{output}");
        return Ok(ExitCode::SUCCESS);
    }
    if path == "run" {
        let path = args
            .next()
            .ok_or("usage: recarve run <arm64-mach-o-executable>")?;
        let guest_args: Vec<_> = std::iter::once(path.clone()).chain(args).collect();
        let bytes = read_file(&path)?;
        #[cfg(feature = "runtime-diagnostics")]
        diagnostics::start()?;
        let result = executable::run(&bytes, &guest_args);
        #[cfg(feature = "runtime-diagnostics")]
        diagnostics::finish()?;
        let status = result.map_err(|error| format!("{path:?}: {error}"))?;
        return Ok(ExitCode::from(status));
    }
    let input = args
        .next()
        .and_then(|value| value.to_str()?.parse::<u64>().ok())
        .ok_or("expected an unsigned 64-bit argument")?;
    if args.next().is_some() {
        return Err("expected exactly two arguments".into());
    }

    println!("{}", run_function(&read_file(&path)?, input)?);
    Ok(ExitCode::SUCCESS)
}

fn read_file(path: &OsStr) -> Result<Vec<u8>, String> {
    fs::read(path).map_err(|error| format!("cannot read {path:?}: {error}"))
}

fn run_function(bytes: &[u8], input: u64) -> Result<u64, String> {
    let image = object::File::parse(bytes).map_err(|error| error.to_string())?;
    if image.format() != BinaryFormat::MachO
        || image.architecture() != Architecture::Aarch64
        || image.kind() != ObjectKind::Relocatable
    {
        return Err("expected a relocatable ARM64 Mach-O object".into());
    }
    let text = image
        .sections()
        .find(|section| {
            section.segment_name() == Ok(Some("__TEXT")) && section.name() == Ok("__text")
        })
        .ok_or("object has no __TEXT,__text section")?;
    if text.relocations().next().is_some() {
        return Err("__TEXT,__text requires relocations".into());
    }
    let code = text.data().map_err(|error| error.to_string())?;
    if code.is_empty() || code.len() % 4 != 0 || code.len() as u64 > RETURN_ADDRESS - CODE_ADDRESS {
        return Err("expected ARM64 instructions that fit in one page".into());
    }

    let mut cpu = Unicorn::new(Arch::ARM64, Mode::LITTLE_ENDIAN).map_err(unicorn_error)?;
    cpu.mem_map(CODE_ADDRESS, PAGE_SIZE, Prot::READ | Prot::WRITE)
        .map_err(unicorn_error)?;
    cpu.mem_write(CODE_ADDRESS, code).map_err(unicorn_error)?;
    cpu.mem_protect(CODE_ADDRESS, PAGE_SIZE, Prot::READ | Prot::EXEC)
        .map_err(unicorn_error)?;
    cpu.reg_write(RegisterARM64::X0, input)
        .map_err(unicorn_error)?;
    cpu.reg_write(RegisterARM64::LR, RETURN_ADDRESS)
        .map_err(unicorn_error)?;
    cpu.emu_start(CODE_ADDRESS, RETURN_ADDRESS, 0, INSTRUCTION_LIMIT)
        .map_err(unicorn_error)?;
    if cpu.reg_read(RegisterARM64::PC).map_err(unicorn_error)? != RETURN_ADDRESS {
        return Err("ARM64 function did not return within the instruction limit".into());
    }
    cpu.reg_read(RegisterARM64::X0).map_err(unicorn_error)
}

fn unicorn_error(error: unicorn_engine::unicorn_const::uc_error) -> String {
    format!("Unicorn: {error:?}")
}
