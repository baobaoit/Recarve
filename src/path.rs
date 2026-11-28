use unicorn_engine::{RegisterARM64::X0, Unicorn, unicorn_const::Prot};

use crate::{
    PAGE_SIZE, errno,
    libsystem::{RuntimeData, STDIN_SLOT},
    memory::c_string_length,
    unicorn_error,
};

const BUFFER: u64 = STDIN_SLOT - 2 * PAGE_SIZE;
const PATH_MAX: usize = 1024;
const INPUT_LIMIT: u64 = 1024 * 1024;

pub fn install(cpu: &mut Unicorn<'_, RuntimeData>) -> Result<(), String> {
    cpu.mem_map(BUFFER, PAGE_SIZE, Prot::READ | Prot::WRITE)
        .map_err(unicorn_error)
}

pub fn dirname(cpu: &mut Unicorn<'_, RuntimeData>) -> Result<(), String> {
    let address = cpu.reg_read(X0).map_err(unicorn_error)?;
    let mut path = Vec::new();
    if address != 0 {
        let length = c_string_length(cpu, address, INPUT_LIMIT)?;
        path.resize(length as usize, 0);
        if length != 0 {
            cpu.mem_read(address, &mut path).map_err(unicorn_error)?;
        }
    }
    let directory = parent_path(&path);
    if directory.len() >= PATH_MAX {
        errno::set(cpu, errno::ENAMETOOLONG)?;
        return cpu.reg_write(X0, 0).map_err(unicorn_error);
    }
    cpu.mem_write(BUFFER, directory).map_err(unicorn_error)?;
    cpu.mem_write(BUFFER + directory.len() as u64, &[0])
        .map_err(unicorn_error)?;
    cpu.reg_write(X0, BUFFER).map_err(unicorn_error)
}

fn parent_path(path: &[u8]) -> &[u8] {
    let Some(last) = path.iter().rposition(|&byte| byte != b'/') else {
        return if path.is_empty() { b"." } else { b"/" };
    };
    let Some(separator) = path[..last].iter().rposition(|&byte| byte == b'/') else {
        return b".";
    };
    let end = path[..separator]
        .iter()
        .rposition(|&byte| byte != b'/')
        .map_or(1, |index| index + 1);
    &path[..end]
}
