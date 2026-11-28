use std::io::{self, Read, Write};

use unicorn_engine::{RegisterARM64, Unicorn, unicorn_const::Prot};

use crate::{PAGE_SIZE, unicorn_error};

pub const LIBSYSTEM_PATH: &[u8] = b"/usr/lib/libSystem.B.dylib";
const WRITE_ADDRESS: u64 = 0x7ffe_ffff_e000;
const READ_ADDRESS: u64 = WRITE_ADDRESS + 4;
const ARM64_RET: [u8; 4] = 0xd65f_03c0_u32.to_le_bytes();
const MAX_IO: usize = 1024 * 1024;

#[derive(Clone, Copy)]
enum Stream {
    Stdin,
    Stdout,
}

pub fn symbol_address(name: &[u8]) -> Option<u64> {
    match name {
        b"_read" => Some(READ_ADDRESS),
        b"_write" => Some(WRITE_ADDRESS),
        _ => None,
    }
}

pub fn install(cpu: &mut Unicorn<'_, Option<String>>) -> Result<(), String> {
    cpu.mem_map(WRITE_ADDRESS, PAGE_SIZE, Prot::READ | Prot::WRITE)
        .map_err(unicorn_error)?;
    for (address, stream) in [
        (WRITE_ADDRESS, Stream::Stdout),
        (READ_ADDRESS, Stream::Stdin),
    ] {
        cpu.mem_write(address, &ARM64_RET).map_err(unicorn_error)?;
        cpu.add_code_hook(address, address, move |cpu, _, _| {
            if let Err(error) = stream.transfer(cpu) {
                *cpu.get_data_mut() = Some(error);
                let _ = cpu.emu_stop();
            }
        })
        .map_err(unicorn_error)?;
    }
    cpu.mem_protect(WRITE_ADDRESS, PAGE_SIZE, Prot::READ | Prot::EXEC)
        .map_err(unicorn_error)?;
    Ok(())
}

impl Stream {
    fn transfer(self, cpu: &mut Unicorn<'_, Option<String>>) -> Result<(), String> {
        let (name, expected_fd, permission) = match self {
            Self::Stdin => ("_read", 0, Prot::WRITE),
            Self::Stdout => ("_write", 1, Prot::READ),
        };
        let descriptor = cpu.reg_read(RegisterARM64::X0).map_err(unicorn_error)? as u32;
        if descriptor != expected_fd {
            return Err(format!(
                "{name} only supports descriptor {expected_fd}, received {descriptor}"
            ));
        }
        let address = cpu.reg_read(RegisterARM64::X1).map_err(unicorn_error)?;
        let count = cpu.reg_read(RegisterARM64::X2).map_err(unicorn_error)?;
        let length = usize::try_from(count)
            .ok()
            .filter(|length| *length <= MAX_IO)
            .ok_or_else(|| format!("{name} buffer exceeds the 1 MiB limit"))?;
        if length == 0 {
            return cpu.reg_write(RegisterARM64::X0, 0).map_err(unicorn_error);
        }
        validate_buffer(cpu, address, count, permission)
            .map_err(|error| format!("{name}: {error}"))?;

        let mut bytes = vec![0; length];
        let transferred = match self {
            Self::Stdin => {
                let read = io::stdin()
                    .lock()
                    .read(&mut bytes)
                    .map_err(|error| format!("_read from stdin: {error}"))?;
                if read != 0 {
                    cpu.mem_write(address, &bytes[..read])
                        .map_err(unicorn_error)?;
                }
                read
            }
            Self::Stdout => {
                cpu.mem_read(address, &mut bytes).map_err(unicorn_error)?;
                let mut stdout = io::stdout().lock();
                let written = stdout
                    .write(&bytes)
                    .map_err(|error| format!("_write to stdout: {error}"))?;
                stdout
                    .flush()
                    .map_err(|error| format!("_write to stdout: {error}"))?;
                written
            }
        };
        cpu.reg_write(RegisterARM64::X0, transferred as u64)
            .map_err(unicorn_error)
    }
}

fn validate_buffer(
    cpu: &Unicorn<'_, Option<String>>,
    address: u64,
    count: u64,
    permission: Prot,
) -> Result<(), String> {
    let end = address
        .checked_add(count - 1)
        .ok_or("buffer address overflows")?;
    let regions = cpu.mem_regions().map_err(unicorn_error)?;
    let mut cursor = address;
    loop {
        let region = regions
            .iter()
            .find(|region| {
                region.begin <= cursor && cursor <= region.end && region.perms & permission.0 != 0
            })
            .ok_or("buffer references guest memory without the required permission")?;
        if region.end >= end {
            return Ok(());
        }
        cursor = region.end + 1;
    }
}
