use std::{
    collections::BTreeMap,
    fs::{File, Metadata},
    io::{self, BufReader, Read},
};

use unicorn_engine::{
    RegisterARM64::{X0, X1},
    Unicorn,
    unicorn_const::Prot,
};

use crate::{errno, libsystem::RuntimeData, memory, path, unicorn_error};

const STREAM_BASE: u64 = 0x7100_0000_0000;

#[derive(Default)]
pub(crate) struct Files {
    next: u32,
    descriptors: BTreeMap<u32, InputFile>,
}

pub(crate) struct InputFile {
    reader: BufReader<File>,
    stream: bool,
    pub eof: bool,
    pub error: bool,
}

impl Files {
    fn insert(&mut self, file: File) -> u32 {
        let descriptor = self.next.max(3);
        self.next = descriptor + 1;
        self.descriptors.insert(
            descriptor,
            InputFile {
                reader: BufReader::new(file),
                stream: false,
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
            .then_some(descriptor)
    }

    pub fn stream(&self, handle: u64) -> Option<&InputFile> {
        self.descriptors.get(&self.stream_descriptor(handle)?)
    }

    pub fn stream_mut(&mut self, handle: u64) -> Option<&mut InputFile> {
        let descriptor = self.stream_descriptor(handle)?;
        self.descriptors.get_mut(&descriptor)
    }

    fn attach_stream(&mut self, descriptor: u32) -> Option<u64> {
        let file = self.descriptors.get_mut(&descriptor)?;
        file.stream = true;
        Some(STREAM_BASE + u64::from(descriptor))
    }

    pub fn contains(&self, descriptor: u32) -> bool {
        self.descriptors.contains_key(&descriptor)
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
}

impl InputFile {
    pub fn read_stdio(&mut self, bytes: &mut [u8]) -> (usize, Option<i32>) {
        diagnostic_scope!("host_io.stream_read", "host_io");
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
}

pub(crate) fn open(cpu: &mut Unicorn<'_, RuntimeData>) -> Result<(), String> {
    let flags = cpu.reg_read(X1).map_err(unicorn_error)? as u32;
    // Darwin O_CLOEXEC is harmless for a descriptor owned by this runtime.
    if flags & !0x0100_0000 != 0 {
        return errno::fail_io(cpu, errno::EINVAL);
    }
    let address = cpu.reg_read(X0).map_err(unicorn_error)?;
    match open_file(cpu, address) {
        Ok(descriptor) => cpu
            .reg_write(X0, u64::from(descriptor))
            .map_err(unicorn_error),
        Err(number) => errno::fail_io(cpu, number),
    }
}

pub(crate) fn fopen(cpu: &mut Unicorn<'_, RuntimeData>) -> Result<(), String> {
    if !read_mode(cpu)? {
        return null_with_error(cpu, errno::EINVAL);
    }
    let address = cpu.reg_read(X0).map_err(unicorn_error)?;
    match open_file(cpu, address) {
        Ok(descriptor) => return_stream(cpu, descriptor),
        Err(number) => null_with_error(cpu, number),
    }
}

pub(crate) fn fdopen(cpu: &mut Unicorn<'_, RuntimeData>) -> Result<(), String> {
    if !read_mode(cpu)? {
        return null_with_error(cpu, errno::EINVAL);
    }
    let descriptor = cpu.reg_read(X0).map_err(unicorn_error)? as u32;
    return_stream(cpu, descriptor)
}

fn read_mode(cpu: &Unicorn<'_, RuntimeData>) -> Result<bool, String> {
    let address = cpu.reg_read(X1).map_err(unicorn_error)?;
    Ok(matches!(
        memory::read_string(cpu, address)?.as_slice(),
        b"r\0" | b"rb\0"
    ))
}

fn open_file(cpu: &mut Unicorn<'_, RuntimeData>, address: u64) -> Result<u32, i32> {
    let path = path::read_path(cpu, address)?;
    let file = {
        diagnostic_scope!("host_io.open", "host_io");
        path.open_read()
            .map_err(|error| errno::from_io_error(error.kind()))?
    };
    Ok(cpu.get_data_mut().files.insert(file))
}

fn return_stream(cpu: &mut Unicorn<'_, RuntimeData>, descriptor: u32) -> Result<(), String> {
    match cpu.get_data_mut().files.attach_stream(descriptor) {
        Some(handle) => cpu.reg_write(X0, handle).map_err(unicorn_error),
        None => null_with_error(cpu, errno::EBADF),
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
