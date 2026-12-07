use std::io::ErrorKind;

use unicorn_engine::{RegisterARM64::X0, Unicorn, unicorn_const::Prot};

use crate::{
    PAGE_SIZE,
    libsystem::{RuntimeData, STDIN_SLOT},
    unicorn_error,
};

const CELL: u64 = STDIN_SLOT - PAGE_SIZE;

// The guest uses Darwin errno values, even when the host uses different numbers.
pub const EIO: i32 = 5;
pub const EBADF: i32 = 9;
pub const ENOMEM: i32 = 12;
pub const EACCES: i32 = 13;
pub const EFAULT: i32 = 14;
pub const EINVAL: i32 = 22;
pub const ERANGE: i32 = 34;
pub const ENAMETOOLONG: i32 = 63;

pub fn install(cpu: &mut Unicorn<'_, RuntimeData>) -> Result<(), String> {
    cpu.mem_map(CELL, PAGE_SIZE, Prot::READ | Prot::WRITE)
        .map_err(unicorn_error)
}

pub fn address(cpu: &mut Unicorn<'_, RuntimeData>) -> Result<(), String> {
    cpu.reg_write(X0, CELL).map_err(unicorn_error)
}

pub fn get(cpu: &Unicorn<'_, RuntimeData>) -> Result<i32, String> {
    let mut bytes = [0; 4];
    cpu.mem_read(CELL, &mut bytes).map_err(unicorn_error)?;
    Ok(i32::from_le_bytes(bytes))
}

pub fn message(value: i32) -> Vec<u8> {
    let text = match value {
        0 => "Undefined error: 0",
        2 => "No such file or directory",
        4 => "Interrupted system call",
        5 => "Input/output error",
        9 => "Bad file descriptor",
        12 => "Cannot allocate memory",
        13 => "Permission denied",
        14 => "Bad address",
        21 => "Is a directory",
        22 => "Invalid argument",
        28 => "No space left on device",
        32 => "Broken pipe",
        34 => "Result too large",
        35 => "Resource temporarily unavailable",
        63 => "File name too long",
        _ => return format!("Unknown error: {value}").into_bytes(),
    };
    text.as_bytes().to_vec()
}

pub fn set(cpu: &mut Unicorn<'_, RuntimeData>, value: i32) -> Result<(), String> {
    diagnostic_scope!("bridge.errno", "bridge");
    cpu.mem_write(CELL, &value.to_le_bytes())
        .map_err(unicorn_error)
}

pub fn fail_io(cpu: &mut Unicorn<'_, RuntimeData>, value: i32) -> Result<(), String> {
    set(cpu, value)?;
    cpu.reg_write(X0, u64::MAX).map_err(unicorn_error)
}

pub fn from_io_error(kind: ErrorKind) -> i32 {
    match kind {
        ErrorKind::NotFound => 2,    // ENOENT
        ErrorKind::Interrupted => 4, // EINTR
        ErrorKind::OutOfMemory => ENOMEM,
        ErrorKind::PermissionDenied => EACCES,
        ErrorKind::AlreadyExists => 17,  // EEXIST
        ErrorKind::CrossesDevices => 18, // EXDEV
        ErrorKind::NotADirectory => 20,  // ENOTDIR
        ErrorKind::IsADirectory => 21,   // EISDIR
        ErrorKind::InvalidInput => EINVAL,
        ErrorKind::StorageFull => 28, // ENOSPC
        ErrorKind::BrokenPipe => 32,  // EPIPE
        ErrorKind::WouldBlock => 35,  // EAGAIN
        _ => EIO,
    }
}
