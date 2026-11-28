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

pub fn pathconf(cpu: &mut Unicorn<'_, RuntimeData>) -> Result<(), String> {
    use unicorn_engine::RegisterARM64::X1;
    let address = cpu.reg_read(X0).map_err(unicorn_error)?;
    let name = cpu.reg_read(X1).map_err(unicorn_error)? as i32;
    let path = read_path(cpu, address)?;
    let limit = match name {
        4 => 255,             // Darwin _PC_NAME_MAX
        5 => PATH_MAX as u64, // Darwin _PC_PATH_MAX
        _ => return errno::fail_io(cpu, errno::EINVAL),
    };
    if let Err(error) = std::fs::metadata(path) {
        return errno::fail_io(cpu, errno::from_io_error(error.kind()));
    }
    cpu.reg_write(X0, limit).map_err(unicorn_error)
}

pub fn realpath(cpu: &mut Unicorn<'_, RuntimeData>) -> Result<(), String> {
    use unicorn_engine::RegisterARM64::X1;
    let address = cpu.reg_read(X0).map_err(unicorn_error)?;
    let destination = cpu.reg_read(X1).map_err(unicorn_error)?;
    let path = read_path(cpu, address)?;
    let path = match std::fs::canonicalize(path) {
        Ok(path) => path,
        Err(error) => return null_with_error(cpu, errno::from_io_error(error.kind())),
    };
    let mut bytes = path.as_os_str().as_encoded_bytes().to_vec();
    if bytes.len() >= PATH_MAX {
        return null_with_error(cpu, errno::ENAMETOOLONG);
    }
    bytes.push(0);
    let destination = if destination == 0 {
        let address = crate::heap::allocate(cpu, bytes.len() as u64)?;
        if address == 0 {
            return null_with_error(cpu, errno::ENOMEM);
        }
        address
    } else {
        destination
    };
    crate::memory::validate_buffer(cpu, destination, bytes.len() as u64, Prot::WRITE)?;
    cpu.mem_write(destination, &bytes).map_err(unicorn_error)?;
    cpu.reg_write(X0, destination).map_err(unicorn_error)
}

pub(crate) fn read_path(
    cpu: &Unicorn<'_, RuntimeData>,
    address: u64,
) -> Result<std::path::PathBuf, String> {
    let mut bytes = crate::memory::read_string(cpu, address)?;
    bytes.pop();
    #[cfg(unix)]
    {
        use std::os::unix::ffi::OsStringExt;
        Ok(std::ffi::OsString::from_vec(bytes).into())
    }
    #[cfg(not(unix))]
    {
        String::from_utf8(bytes)
            .map(Into::into)
            .map_err(|error| error.to_string())
    }
}

fn null_with_error(cpu: &mut Unicorn<'_, RuntimeData>, number: i32) -> Result<(), String> {
    errno::set(cpu, number)?;
    cpu.reg_write(X0, 0).map_err(unicorn_error)
}
