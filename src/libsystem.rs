use std::io::{self, Write};

use unicorn_engine::{RegisterARM64, Unicorn, unicorn_const::Prot};

use crate::{PAGE_SIZE, unicorn_error};

pub const LIBSYSTEM_PATH: &[u8] = b"/usr/lib/libSystem.B.dylib";
pub const WRITE_ADDRESS: u64 = 0x7ffe_ffff_e000;
const ARM64_RET: [u8; 4] = 0xd65f_03c0_u32.to_le_bytes();
const MAX_WRITE: usize = 1024 * 1024;

pub fn install(cpu: &mut Unicorn<'_, Option<String>>) -> Result<(), String> {
    cpu.mem_map(WRITE_ADDRESS, PAGE_SIZE, Prot::READ | Prot::WRITE)
        .map_err(unicorn_error)?;
    cpu.mem_write(WRITE_ADDRESS, &ARM64_RET)
        .map_err(unicorn_error)?;
    cpu.mem_protect(WRITE_ADDRESS, PAGE_SIZE, Prot::READ | Prot::EXEC)
        .map_err(unicorn_error)?;
    cpu.add_code_hook(WRITE_ADDRESS, WRITE_ADDRESS, |cpu, _, _| {
        if let Err(error) = write_stdout(cpu) {
            *cpu.get_data_mut() = Some(error);
            let _ = cpu.emu_stop();
        }
    })
    .map_err(unicorn_error)?;
    Ok(())
}

fn write_stdout(cpu: &mut Unicorn<'_, Option<String>>) -> Result<(), String> {
    let descriptor = cpu.reg_read(RegisterARM64::X0).map_err(unicorn_error)? as u32;
    if descriptor != 1 {
        return Err(format!(
            "_write only supports stdout, received descriptor {descriptor}"
        ));
    }
    let address = cpu.reg_read(RegisterARM64::X1).map_err(unicorn_error)?;
    let count = cpu.reg_read(RegisterARM64::X2).map_err(unicorn_error)?;
    let length = usize::try_from(count)
        .ok()
        .filter(|length| *length <= MAX_WRITE)
        .ok_or("_write buffer exceeds the 1 MiB limit")?;
    if length == 0 {
        return cpu.reg_write(RegisterARM64::X0, 0).map_err(unicorn_error);
    }
    let end = address
        .checked_add(count - 1)
        .ok_or("_write buffer address overflows")?;
    let regions = cpu.mem_regions().map_err(unicorn_error)?;
    let mut cursor = address;
    loop {
        let region = regions
            .iter()
            .find(|region| {
                region.begin <= cursor && cursor <= region.end && region.perms & Prot::READ.0 != 0
            })
            .ok_or("_write buffer references unreadable guest memory")?;
        if region.end >= end {
            break;
        }
        cursor = region.end + 1;
    }
    let mut bytes = vec![0; length];
    cpu.mem_read(address, &mut bytes).map_err(unicorn_error)?;
    let mut stdout = io::stdout().lock();
    let written = stdout
        .write(&bytes)
        .map_err(|error| format!("_write to stdout: {error}"))?;
    stdout
        .flush()
        .map_err(|error| format!("_write to stdout: {error}"))?;
    cpu.reg_write(RegisterARM64::X0, written as u64)
        .map_err(unicorn_error)
}
