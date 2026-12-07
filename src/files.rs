use std::{
    collections::BTreeMap,
    fs::{File, Metadata},
    io::{self, BufReader, Read, Seek, SeekFrom, Write},
};

use unicorn_engine::{
    RegisterARM64::{SP, X0, X1, X2},
    Unicorn,
    unicorn_const::Prot,
};

use crate::{errno, libsystem::RuntimeData, memory, path, unicorn_error};
use path::OpenRequest;

const STREAM_BASE: u64 = 0x7100_0000_0000;
const O_APPEND: u32 = 0x0008;
const O_CREAT: u32 = 0x0200;
const O_TRUNC: u32 = 0x0400;
const O_EXCL: u32 = 0x0800;
const O_CLOEXEC: u32 = 0x0100_0000;

#[derive(Default)]
pub(crate) struct Files {
    next: u32,
    descriptors: BTreeMap<u32, InputFile>,
}

pub(crate) struct InputFile {
    reader: BufReader<File>,
    access: OpenRequest,
    stream: Option<OpenRequest>,
    pub eof: bool,
    pub error: bool,
}

impl Files {
    fn insert(&mut self, file: File, access: OpenRequest) -> u32 {
        let descriptor = self.next.max(3);
        self.next = descriptor + 1;
        self.descriptors.insert(
            descriptor,
            InputFile {
                reader: BufReader::new(file),
                access,
                stream: None,
                eof: false,
                error: false,
            },
        );
        descriptor
    }

    pub fn stream_descriptor(&self, handle: u64) -> Option<u32> {
        let descriptor = u32::try_from(handle.checked_sub(STREAM_BASE)?).ok()?;
        self.descriptors
            .get(&descriptor)?
            .stream
            .map(|_| descriptor)
    }

    pub fn stream(&self, handle: u64) -> Option<&InputFile> {
        self.descriptors.get(&self.stream_descriptor(handle)?)
    }

    pub fn stream_mut(&mut self, handle: u64) -> Option<&mut InputFile> {
        let descriptor = self.stream_descriptor(handle)?;
        self.descriptors.get_mut(&descriptor)
    }

    fn attach_stream(&mut self, descriptor: u32, mode: OpenRequest) -> Option<u64> {
        let file = self.descriptors.get_mut(&descriptor)?;
        if mode.read && !file.access.read
            || mode.write && !file.access.write
            || mode.append && !file.access.append
        {
            return None;
        }
        file.stream = Some(mode);
        Some(STREAM_BASE + u64::from(descriptor))
    }

    pub fn can_access(&self, descriptor: u32, write: bool) -> bool {
        self.descriptors.get(&descriptor).is_some_and(|file| {
            if write {
                file.access.write
            } else {
                file.access.read
            }
        })
    }

    pub fn close(&mut self, descriptor: u32) -> bool {
        self.descriptors.remove(&descriptor).is_some()
    }

    pub fn read(&mut self, descriptor: u32, bytes: &mut [u8]) -> io::Result<usize> {
        diagnostic_scope!("host_io.file_read", "host_io");
        self.descriptors
            .get_mut(&descriptor)
            .ok_or(io::ErrorKind::InvalidInput)?
            .reader
            .read(bytes)
    }

    pub fn write(&mut self, descriptor: u32, bytes: &[u8]) -> io::Result<usize> {
        self.descriptors
            .get_mut(&descriptor)
            .ok_or(io::ErrorKind::InvalidInput)?
            .write(bytes)
    }
}

impl InputFile {
    pub fn read_stdio(&mut self, bytes: &mut [u8]) -> (usize, Option<i32>) {
        diagnostic_scope!("host_io.stream_read", "host_io");
        if !self.stream.is_some_and(|mode| mode.read) {
            self.error = true;
            return (0, Some(errno::EBADF));
        }
        let mut transferred = 0;
        while !self.eof && transferred < bytes.len() {
            match self.reader.read(&mut bytes[transferred..]) {
                Ok(0) => self.eof = true,
                Ok(count) => transferred += count,
                Err(error) if error.kind() == io::ErrorKind::Interrupted => {}
                Err(error) => {
                    self.error = true;
                    return (transferred, Some(errno::from_io_error(error.kind())));
                }
            }
        }
        (transferred, None)
    }

    fn write(&mut self, bytes: &[u8]) -> io::Result<usize> {
        if !self.reader.buffer().is_empty() {
            self.reader.seek(SeekFrom::Current(0))?;
        }
        self.reader.get_mut().write(bytes)
    }

    pub fn write_stdio(&mut self, bytes: &[u8]) -> (usize, Option<i32>) {
        if !self.stream.is_some_and(|mode| mode.write) {
            self.error = true;
            return (0, Some(errno::EBADF));
        }
        let mut count = 0;
        while count < bytes.len() {
            let reason = match self.write(&bytes[count..]) {
                Ok(0) => errno::EIO,
                Ok(written) => {
                    count += written;
                    continue;
                }
                Err(error) if error.kind() == io::ErrorKind::Interrupted => continue,
                Err(error) => errno::from_io_error(error.kind()),
            };
            self.error = true;
            return (count, Some(reason));
        }
        (count, None)
    }
}

pub(crate) fn open(cpu: &mut Unicorn<'_, RuntimeData>) -> Result<(), String> {
    let flags = cpu.reg_read(X1).map_err(unicorn_error)? as u32;
    let Some(mut mode) = open_mode(flags) else {
        return errno::fail_io(cpu, errno::EINVAL);
    };
    if mode.create {
        // Darwin arm64 passes variadic arguments on the guest stack.
        let address = cpu.reg_read(SP).map_err(unicorn_error)?;
        let mut bytes = [0; 4];
        if memory::validate_buffer(cpu, address, 4, Prot::READ).is_err() {
            return errno::fail_io(cpu, errno::EFAULT);
        }
        cpu.mem_read(address, &mut bytes).map_err(unicorn_error)?;
        mode.mode = u32::from_le_bytes(bytes) & 0o777;
    }
    let address = cpu.reg_read(X0).map_err(unicorn_error)?;
    match open_file(cpu, address, mode) {
        Ok(descriptor) => cpu
            .reg_write(X0, u64::from(descriptor))
            .map_err(unicorn_error),
        Err(number) => errno::fail_io(cpu, number),
    }
}

pub(crate) fn fopen(cpu: &mut Unicorn<'_, RuntimeData>) -> Result<(), String> {
    let mode = match stream_mode(cpu) {
        Ok(mode) => mode,
        Err(error) => return null_with_error(cpu, error),
    };
    let address = cpu.reg_read(X0).map_err(unicorn_error)?;
    match open_file(cpu, address, mode) {
        Ok(descriptor) => return_stream(cpu, descriptor, mode),
        Err(number) => null_with_error(cpu, number),
    }
}

pub(crate) fn fdopen(cpu: &mut Unicorn<'_, RuntimeData>) -> Result<(), String> {
    let mode = match stream_mode(cpu) {
        Ok(mode) => mode,
        Err(error) => return null_with_error(cpu, error),
    };
    let descriptor = cpu.reg_read(X0).map_err(unicorn_error)? as u32;
    return_stream(cpu, descriptor, mode)
}

fn open_mode(flags: u32) -> Option<OpenRequest> {
    if flags & !(3 | O_APPEND | O_CREAT | O_TRUNC | O_EXCL | O_CLOEXEC) != 0 || flags & 3 == 3 {
        return None;
    }
    let write = flags & 3 != 0;
    let create = flags & O_CREAT != 0;
    let append = flags & O_APPEND != 0;
    let truncate = flags & O_TRUNC != 0;
    if cfg!(windows) && (!write && (create || truncate || append) || append && truncate) {
        return None;
    }
    Some(OpenRequest {
        read: flags & 3 != 1,
        write,
        append,
        create,
        exclusive: create && flags & O_EXCL != 0,
        truncate,
        mode: 0o666,
    })
}

fn stream_mode(cpu: &Unicorn<'_, RuntimeData>) -> Result<OpenRequest, i32> {
    let address = cpu.reg_read(X1).map_err(|_| errno::EFAULT)?;
    let bytes = memory::read_string(cpu, address).map_err(|_| errno::EFAULT)?;
    let (&kind, tail) = bytes.split_first().ok_or(errno::EINVAL)?;
    let update = match tail {
        b"\0" | b"b\0" => false,
        b"+\0" | b"+b\0" | b"b+\0" => true,
        _ => return Err(errno::EINVAL),
    };
    let flags = match kind {
        b'r' => {
            if update {
                2
            } else {
                0
            }
        }
        b'w' => (if update { 2 } else { 1 }) | O_CREAT | O_TRUNC,
        b'a' => (if update { 2 } else { 1 }) | O_CREAT | O_APPEND,
        _ => return Err(errno::EINVAL),
    };
    open_mode(flags).ok_or(errno::EINVAL)
}

fn open_file(
    cpu: &mut Unicorn<'_, RuntimeData>,
    address: u64,
    mode: OpenRequest,
) -> Result<u32, i32> {
    let path = path::read_path(cpu, address)?;
    let file = {
        diagnostic_scope!("host_io.open", "host_io");
        path.open(mode)
            .map_err(|error| errno::from_io_error(error.kind()))?
    };
    Ok(cpu.get_data_mut().files.insert(file, mode))
}

fn return_stream(
    cpu: &mut Unicorn<'_, RuntimeData>,
    descriptor: u32,
    mode: OpenRequest,
) -> Result<(), String> {
    match cpu.get_data_mut().files.attach_stream(descriptor, mode) {
        Some(handle) => cpu.reg_write(X0, handle).map_err(unicorn_error),
        None => null_with_error(cpu, errno::EBADF),
    }
}

pub(crate) fn lseek(cpu: &mut Unicorn<'_, RuntimeData>) -> Result<(), String> {
    let descriptor = cpu.reg_read(X0).map_err(unicorn_error)? as u32;
    let offset = cpu.reg_read(X1).map_err(unicorn_error)? as i64;
    let whence = cpu.reg_read(X2).map_err(unicorn_error)? as i32;
    let position = match whence {
        0 if offset >= 0 => SeekFrom::Start(offset as u64),
        1 => SeekFrom::Current(offset),
        2 => SeekFrom::End(offset),
        _ => return errno::fail_io(cpu, errno::EINVAL),
    };
    let Some(file) = cpu.get_data_mut().files.descriptors.get_mut(&descriptor) else {
        let closed = cpu.get_data().closed_descriptors.get(descriptor as usize);
        return errno::fail_io(
            cpu,
            if closed == Some(&false) {
                29
            } else {
                errno::EBADF
            },
        );
    };
    match file.reader.seek(position) {
        Ok(offset) if offset <= i64::MAX as u64 => {
            file.eof = false;
            cpu.reg_write(X0, offset).map_err(unicorn_error)
        }
        Ok(_) => errno::fail_io(cpu, errno::EINVAL),
        Err(error) => errno::fail_io(cpu, errno::from_io_error(error.kind())),
    }
}

pub(crate) fn mkdir(cpu: &mut Unicorn<'_, RuntimeData>) -> Result<(), String> {
    let address = cpu.reg_read(X0).map_err(unicorn_error)?;
    let mode = cpu.reg_read(X1).map_err(unicorn_error)? as u32 & 0o777;
    let result = path::read_path(cpu, address).and_then(|path| {
        path.mkdir(mode)
            .map_err(|error| errno::from_io_error(error.kind()))
    });
    status(cpu, result)
}

pub(crate) fn unlink(cpu: &mut Unicorn<'_, RuntimeData>) -> Result<(), String> {
    let address = cpu.reg_read(X0).map_err(unicorn_error)?;
    let result = path::read_path(cpu, address).and_then(|path| {
        path.unlink()
            .map_err(|error| errno::from_io_error(error.kind()))
    });
    status(cpu, result)
}

pub(crate) fn rename(cpu: &mut Unicorn<'_, RuntimeData>) -> Result<(), String> {
    let source = cpu.reg_read(X0).map_err(unicorn_error)?;
    let dest = cpu.reg_read(X1).map_err(unicorn_error)?;
    let result = path::read_path(cpu, source).and_then(|source| {
        let dest = path::read_path(cpu, dest)?;
        source
            .rename(&dest)
            .map_err(|error| errno::from_io_error(error.kind()))
    });
    status(cpu, result)
}

fn status(cpu: &mut Unicorn<'_, RuntimeData>, result: Result<(), i32>) -> Result<(), String> {
    match result {
        Ok(()) => cpu.reg_write(X0, 0).map_err(unicorn_error),
        Err(error) => errno::fail_io(cpu, error),
    }
}

fn null_with_error(cpu: &mut Unicorn<'_, RuntimeData>, number: i32) -> Result<(), String> {
    errno::set(cpu, number)?;
    cpu.reg_write(X0, 0).map_err(unicorn_error)
}

pub(crate) fn fstat(cpu: &mut Unicorn<'_, RuntimeData>) -> Result<(), String> {
    let descriptor = cpu.reg_read(X0).map_err(unicorn_error)? as u32;
    let Some(file) = cpu.get_data().files.descriptors.get(&descriptor) else {
        return errno::fail_io(cpu, errno::EBADF);
    };
    write_stat(cpu, file.reader.get_ref().metadata())
}

pub(crate) fn stat(cpu: &mut Unicorn<'_, RuntimeData>) -> Result<(), String> {
    let address = cpu.reg_read(X0).map_err(unicorn_error)?;
    let path = match path::read_path(cpu, address) {
        Ok(path) => path,
        Err(error) => return errno::fail_io(cpu, error),
    };
    write_stat(cpu, path.metadata())
}

fn write_stat(
    cpu: &mut Unicorn<'_, RuntimeData>,
    result: io::Result<Metadata>,
) -> Result<(), String> {
    let metadata = match result {
        Ok(metadata) => metadata,
        Err(error) => return errno::fail_io(cpu, errno::from_io_error(error.kind())),
    };
    // Darwin arm64 struct stat. Provide the mode and size used by jq.
    let mut bytes = [0u8; 144];
    let mode: u16 = if metadata.is_dir() {
        0o040000
    } else if metadata.is_file() {
        0o100000
    } else {
        0
    };
    bytes[4..6].copy_from_slice(&mode.to_le_bytes());
    bytes[96..104].copy_from_slice(&metadata.len().to_le_bytes());
    let address = cpu.reg_read(X1).map_err(unicorn_error)?;
    if memory::validate_buffer(cpu, address, bytes.len() as u64, Prot::WRITE).is_err() {
        return errno::fail_io(cpu, errno::EFAULT);
    }
    cpu.mem_write(address, &bytes).map_err(unicorn_error)?;
    cpu.reg_write(X0, 0).map_err(unicorn_error)
}
