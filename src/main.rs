use std::{env, fs, process::ExitCode};

mod inspect;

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
        Ok(output) => {
            println!("{output}");
            ExitCode::SUCCESS
        }
        Err(error) => {
            eprintln!("recarve: {error}");
            ExitCode::FAILURE
        }
    }
}

fn run() -> Result<String, String> {
    let mut args = env::args_os().skip(1);
    let Some(path) = args.next() else {
        return Err(concat!(
            "usage: recarve inspect <mach-o-file>\n",
            "       recarve <arm64-mach-o-object> <u64-argument>"
        )
        .into());
    };
    if path == "inspect" {
        let path = args.next().ok_or("usage: recarve inspect <mach-o-file>")?;
        if args.next().is_some() {
            return Err("inspect expects one Mach-O file".into());
        }
        let bytes = fs::read(&path).map_err(|error| format!("cannot read {path:?}: {error}"))?;
        return inspect::describe(&bytes).map_err(|error| format!("{path:?}: {error}"));
    }
    let input = args
        .next()
        .and_then(|value| value.to_str()?.parse::<u64>().ok())
        .ok_or("expected an unsigned 64-bit argument")?;
    if args.next().is_some() {
        return Err("expected exactly two arguments".into());
    }

    let bytes = fs::read(&path).map_err(|error| format!("cannot read {path:?}: {error}"))?;
    run_function(&bytes, input).map(|value| value.to_string())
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
