use std::io::{self, Read, Write};

use unicorn_engine::{RegisterARM64, Unicorn, unicorn_const::Prot};

use crate::{
    PAGE_SIZE, errno, heap, locale, math, memory, memory::validate_buffer, process, unicorn_error,
};

pub const LIBSYSTEM_PATH: &[u8] = b"/usr/lib/libSystem.B.dylib";
const WRITE_ADDRESS: u64 = 0x7ffe_ffff_e000;
const READ_ADDRESS: u64 = WRITE_ADDRESS + 4;
const GETC_ADDRESS: u64 = READ_ADDRESS + 4;
const FWRITE_ADDRESS: u64 = GETC_ADDRESS + 4;
const FREAD_ADDRESS: u64 = FWRITE_ADDRESS + 4;
const FEOF_ADDRESS: u64 = FREAD_ADDRESS + 4;
const FERROR_ADDRESS: u64 = FEOF_ADDRESS + 4;
const MALLOC_ADDRESS: u64 = FERROR_ADDRESS + 4;
const CALLOC_ADDRESS: u64 = MALLOC_ADDRESS + 4;
const REALLOC_ADDRESS: u64 = CALLOC_ADDRESS + 4;
const FREE_ADDRESS: u64 = REALLOC_ADDRESS + 4;
const MEMCPY_ADDRESS: u64 = FREE_ADDRESS + 4;
const MEMMOVE_ADDRESS: u64 = MEMCPY_ADDRESS + 4;
const MEMSET_ADDRESS: u64 = MEMMOVE_ADDRESS + 4;
const MEMCMP_ADDRESS: u64 = MEMSET_ADDRESS + 4;
const STRLEN_ADDRESS: u64 = MEMCMP_ADDRESS + 4;
const BZERO_ADDRESS: u64 = STRLEN_ADDRESS + 4;
const MEMCPY_CHK_ADDRESS: u64 = BZERO_ADDRESS + 4;
const MASKRUNE_ADDRESS: u64 = MEMCPY_CHK_ADDRESS + 4;
const SETLOCALE_ADDRESS: u64 = MASKRUNE_ADDRESS + 4;
const ASSERT_ADDRESS: u64 = SETLOCALE_ADDRESS + 4;
const STACK_PROBE_ADDRESS: u64 = ASSERT_ADDRESS + 4;
const STACK_FAIL_ADDRESS: u64 = STACK_PROBE_ADDRESS + 4;
const ABORT_ADDRESS: u64 = STACK_FAIL_ADDRESS + 4;
const ERRNO_ADDRESS: u64 = ABORT_ADDRESS + 4;
const FPUTC_ADDRESS: u64 = ERRNO_ADDRESS + 4;
const FPUTS_ADDRESS: u64 = FPUTC_ADDRESS + 4;
const FFLUSH_ADDRESS: u64 = FPUTS_ADDRESS + 4;
const FILENO_ADDRESS: u64 = FFLUSH_ADDRESS + 4;
const ATEXIT_ADDRESS: u64 = FILENO_ADDRESS + 4;
const EXIT_ADDRESS: u64 = ATEXIT_ADDRESS + 4;
const IMMEDIATE_EXIT_ADDRESS: u64 = EXIT_ADDRESS + 4;
const ATOI_ADDRESS: u64 = IMMEDIATE_EXIT_ADDRESS + 4;
const STRTOL_ADDRESS: u64 = ATOI_ADDRESS + 4;
const CLEARERR_ADDRESS: u64 = STRTOL_ADDRESS + 4;
const CLOSE_ADDRESS: u64 = CLEARERR_ADDRESS + 4;
const DIRNAME_ADDRESS: u64 = CLOSE_ADDRESS + 4;
const GETENV_ADDRESS: u64 = DIRNAME_ADDRESS + 4;
const SETENV_ADDRESS: u64 = GETENV_ADDRESS + 4;
const UNSETENV_ADDRESS: u64 = SETENV_ADDRESS + 4;
pub(crate) const MATH_BASE: u64 = UNSETENV_ADDRESS + 4;
pub(crate) const STDIN_SLOT: u64 = WRITE_ADDRESS - PAGE_SIZE;
const STDOUT_SLOT: u64 = STDIN_SLOT + 8;
const STDIN_FILE: u64 = STDOUT_SLOT + 8;
const STDOUT_FILE: u64 = STDIN_FILE + 8;
// Offset 32 is the process stack guard.
const STDERR_SLOT: u64 = STDIN_SLOT + 40;
const STDERR_FILE: u64 = STDERR_SLOT + 8;
const ARM64_RET: [u8; 4] = 0xd65f_03c0_u32.to_le_bytes();
const MAX_IO: usize = 1024 * 1024;

#[derive(Default)]
pub struct RuntimeData {
    pub bridge_error: Option<String>,
    pub termination: Option<process::Termination>,
    pub exit_callbacks: Vec<u64>,
    pub heap: heap::Heap,
    pub environment: crate::environment::Environment,
    stdin_eof: bool,
    stdin_error: bool,
    stdout_error: bool,
    stderr_error: bool,
    closed_descriptors: [bool; 3],
}

#[derive(Clone, Copy)]
enum Output {
    Stdout,
    Stderr,
}

type Bridge = fn(&mut Unicorn<'_, RuntimeData>) -> Result<(), String>;

pub fn symbol_address(name: &[u8]) -> Option<u64> {
    match name {
        b"_read" => Some(READ_ADDRESS),
        b"_write" => Some(WRITE_ADDRESS),
        b"_getc" => Some(GETC_ADDRESS),
        b"_fwrite" => Some(FWRITE_ADDRESS),
        b"_fread" => Some(FREAD_ADDRESS),
        b"_feof" => Some(FEOF_ADDRESS),
        b"_ferror" => Some(FERROR_ADDRESS),
        b"_clearerr" => Some(CLEARERR_ADDRESS),
        b"_close" => Some(CLOSE_ADDRESS),
        b"_fputc" => Some(FPUTC_ADDRESS),
        b"_fputs" => Some(FPUTS_ADDRESS),
        b"_fflush" => Some(FFLUSH_ADDRESS),
        b"_fileno" => Some(FILENO_ADDRESS),
        b"_atexit" => Some(ATEXIT_ADDRESS),
        b"_exit" => Some(EXIT_ADDRESS),
        b"__exit" | b"__Exit" => Some(IMMEDIATE_EXIT_ADDRESS),
        b"_malloc" => Some(MALLOC_ADDRESS),
        b"_calloc" => Some(CALLOC_ADDRESS),
        b"_realloc" => Some(REALLOC_ADDRESS),
        b"_free" => Some(FREE_ADDRESS),
        b"_memcpy" => Some(MEMCPY_ADDRESS),
        b"_memmove" => Some(MEMMOVE_ADDRESS),
        b"_memset" => Some(MEMSET_ADDRESS),
        b"_memcmp" => Some(MEMCMP_ADDRESS),
        b"_strlen" => Some(STRLEN_ADDRESS),
        b"_bzero" => Some(BZERO_ADDRESS),
        b"___memcpy_chk" => Some(MEMCPY_CHK_ADDRESS),
        b"__DefaultRuneLocale" => Some(locale::RUNE_LOCALE_ADDRESS),
        b"___maskrune" => Some(MASKRUNE_ADDRESS),
        b"_setlocale" => Some(SETLOCALE_ADDRESS),
        b"___assert_rtn" => Some(ASSERT_ADDRESS),
        b"___chkstk_darwin" => Some(STACK_PROBE_ADDRESS),
        b"___stack_chk_fail" => Some(STACK_FAIL_ADDRESS),
        b"___stack_chk_guard" => Some(process::STACK_GUARD_ADDRESS),
        b"_abort" => Some(ABORT_ADDRESS),
        b"___error" => Some(ERRNO_ADDRESS),
        b"___stdinp" => Some(STDIN_SLOT),
        b"___stdoutp" => Some(STDOUT_SLOT),
        b"___stderrp" => Some(STDERR_SLOT),
        b"_atoi" => Some(ATOI_ADDRESS),
        b"_strtol" => Some(STRTOL_ADDRESS),
        b"_dirname" => Some(DIRNAME_ADDRESS),
        b"_environ" => Some(crate::environment::ENVIRON_ADDRESS),
        b"_getenv" => Some(GETENV_ADDRESS),
        b"_setenv" => Some(SETENV_ADDRESS),
        b"_unsetenv" => Some(UNSETENV_ADDRESS),
        _ => math::symbol_address(name),
    }
}

pub fn install(cpu: &mut Unicorn<'_, RuntimeData>) -> Result<(), String> {
    cpu.mem_map(STDIN_SLOT, PAGE_SIZE, Prot::READ | Prot::WRITE)
        .map_err(unicorn_error)?;
    // Darwin imports pointer variables. The pointed-to FILE handles are opaque in the guest.
    cpu.mem_write(STDIN_SLOT, &STDIN_FILE.to_le_bytes())
        .map_err(unicorn_error)?;
    cpu.mem_write(STDOUT_SLOT, &STDOUT_FILE.to_le_bytes())
        .map_err(unicorn_error)?;
    cpu.mem_write(STDERR_SLOT, &STDERR_FILE.to_le_bytes())
        .map_err(unicorn_error)?;
    locale::install(cpu)?;
    process::install(cpu)?;
    errno::install(cpu)?;
    crate::path::install(cpu)?;
    crate::environment::install(cpu)?;
    cpu.mem_protect(STDIN_SLOT, PAGE_SIZE, Prot::READ)
        .map_err(unicorn_error)?;

    cpu.mem_map(WRITE_ADDRESS, PAGE_SIZE, Prot::READ | Prot::WRITE)
        .map_err(unicorn_error)?;
    let bridges: [(u64, Bridge); 40] = [
        (WRITE_ADDRESS, write_descriptor),
        (READ_ADDRESS, read_descriptor),
        (GETC_ADDRESS, getc),
        (FWRITE_ADDRESS, fwrite),
        (FREAD_ADDRESS, fread),
        (FEOF_ADDRESS, feof),
        (FERROR_ADDRESS, ferror),
        (CLEARERR_ADDRESS, clearerr),
        (CLOSE_ADDRESS, close_descriptor),
        (DIRNAME_ADDRESS, crate::path::dirname),
        (GETENV_ADDRESS, crate::environment::getenv),
        (SETENV_ADDRESS, crate::environment::setenv),
        (UNSETENV_ADDRESS, crate::environment::unsetenv),
        (FPUTC_ADDRESS, fputc),
        (FPUTS_ADDRESS, fputs),
        (FFLUSH_ADDRESS, fflush),
        (FILENO_ADDRESS, fileno),
        (ATEXIT_ADDRESS, process::atexit),
        (EXIT_ADDRESS, process::exit),
        (IMMEDIATE_EXIT_ADDRESS, process::immediate_exit),
        (ATOI_ADDRESS, crate::number::atoi),
        (STRTOL_ADDRESS, crate::number::strtol),
        (MALLOC_ADDRESS, heap::malloc),
        (CALLOC_ADDRESS, heap::calloc),
        (REALLOC_ADDRESS, heap::realloc),
        (FREE_ADDRESS, heap::free),
        (MEMCPY_ADDRESS, memory::copy),
        (MEMMOVE_ADDRESS, memory::copy),
        (MEMSET_ADDRESS, memory::set),
        (MEMCMP_ADDRESS, memory::compare),
        (STRLEN_ADDRESS, memory::string_length),
        (BZERO_ADDRESS, memory::zero),
        (MEMCPY_CHK_ADDRESS, memory::checked_copy),
        (MASKRUNE_ADDRESS, locale::mask_rune),
        (SETLOCALE_ADDRESS, locale::set_locale),
        (ASSERT_ADDRESS, process::assertion),
        (STACK_PROBE_ADDRESS, process::stack_probe),
        (STACK_FAIL_ADDRESS, process::stack_fail),
        (ABORT_ADDRESS, process::abort),
        (ERRNO_ADDRESS, errno::address),
    ];
    for (address, bridge) in bridges {
        install_bridge(cpu, address, bridge)?;
    }
    math::install(cpu)?;
    cpu.mem_protect(WRITE_ADDRESS, PAGE_SIZE, Prot::READ | Prot::EXEC)
        .map_err(unicorn_error)?;
    Ok(())
}

pub(crate) fn install_bridge<F>(
    cpu: &mut Unicorn<'_, RuntimeData>,
    address: u64,
    bridge: F,
) -> Result<(), String>
where
    F: Fn(&mut Unicorn<'_, RuntimeData>) -> Result<(), String> + 'static,
{
    cpu.mem_write(address, &ARM64_RET).map_err(unicorn_error)?;
    cpu.add_code_hook(address, address, move |cpu, _, _| {
        if let Err(error) = bridge(cpu) {
            cpu.get_data_mut().bridge_error = Some(error);
            let _ = cpu.emu_stop();
        }
    })
    .map_err(unicorn_error)?;
    Ok(())
}

fn getc(cpu: &mut Unicorn<'_, RuntimeData>) -> Result<(), String> {
    let stream = cpu.reg_read(RegisterARM64::X0).map_err(unicorn_error)?;
    if stream != STDIN_FILE {
        return Err("_getc only supports stdin".into());
    }
    let mut byte = [0];
    let read = read_stdio(cpu, &mut byte)?;
    let result = if read == 0 {
        u32::MAX
    } else {
        u32::from(byte[0])
    };
    cpu.reg_write(RegisterARM64::X0, u64::from(result))
        .map_err(unicorn_error)
}

fn fread(cpu: &mut Unicorn<'_, RuntimeData>) -> Result<(), String> {
    let address = cpu.reg_read(RegisterARM64::X0).map_err(unicorn_error)?;
    let size = cpu.reg_read(RegisterARM64::X1).map_err(unicorn_error)?;
    let count = cpu.reg_read(RegisterARM64::X2).map_err(unicorn_error)?;
    let stream = cpu.reg_read(RegisterARM64::X3).map_err(unicorn_error)?;
    let total = size
        .checked_mul(count)
        .filter(|total| *total <= MAX_IO as u64)
        .ok_or("_fread buffer exceeds the 1 MiB limit")?;
    if total == 0 {
        return cpu.reg_write(RegisterARM64::X0, 0).map_err(unicorn_error);
    }
    if stream != STDIN_FILE {
        return Err("_fread only supports stdin".into());
    }
    validate_buffer(cpu, address, total, Prot::WRITE)
        .map_err(|error| format!("_fread: {error}"))?;
    let mut bytes = vec![0; total as usize];
    let read = read_stdio(cpu, &mut bytes)?;
    if read != 0 {
        cpu.mem_write(address, &bytes[..read])
            .map_err(unicorn_error)?;
    }
    cpu.reg_write(RegisterARM64::X0, read as u64 / size)
        .map_err(unicorn_error)
}

fn read_stdio(cpu: &mut Unicorn<'_, RuntimeData>, bytes: &mut [u8]) -> Result<usize, String> {
    if cpu.get_data().stdin_eof {
        return Ok(0);
    }
    if cpu.get_data().closed_descriptors[0] {
        cpu.get_data_mut().stdin_error = true;
        errno::set(cpu, errno::EBADF)?;
        return Ok(0);
    }
    let mut stdin = io::stdin().lock();
    let mut transferred = 0;
    while transferred < bytes.len() {
        match stdin.read(&mut bytes[transferred..]) {
            Ok(0) => {
                cpu.get_data_mut().stdin_eof = true;
                break;
            }
            Ok(count) => transferred += count,
            Err(error) if error.kind() == io::ErrorKind::Interrupted => continue,
            Err(error) => {
                cpu.get_data_mut().stdin_error = true;
                errno::set(cpu, errno::from_io_error(error.kind()))?;
                break;
            }
        }
    }
    Ok(transferred)
}

fn feof(cpu: &mut Unicorn<'_, RuntimeData>) -> Result<(), String> {
    let stream = cpu.reg_read(RegisterARM64::X0).map_err(unicorn_error)?;
    let eof = match stream {
        STDIN_FILE => cpu.get_data().stdin_eof,
        STDOUT_FILE | STDERR_FILE => false,
        _ => return Err("_feof expects a standard stream".into()),
    };
    cpu.reg_write(RegisterARM64::X0, u64::from(eof))
        .map_err(unicorn_error)
}

fn ferror(cpu: &mut Unicorn<'_, RuntimeData>) -> Result<(), String> {
    let stream = cpu.reg_read(RegisterARM64::X0).map_err(unicorn_error)?;
    let error = match stream {
        STDIN_FILE => cpu.get_data().stdin_error,
        STDOUT_FILE => cpu.get_data().stdout_error,
        STDERR_FILE => cpu.get_data().stderr_error,
        _ => return Err("_ferror expects a standard stream".into()),
    };
    cpu.reg_write(RegisterARM64::X0, u64::from(error))
        .map_err(unicorn_error)
}

fn clearerr(cpu: &mut Unicorn<'_, RuntimeData>) -> Result<(), String> {
    let stream = cpu.reg_read(RegisterARM64::X0).map_err(unicorn_error)?;
    let state = cpu.get_data_mut();
    match stream {
        STDIN_FILE => {
            state.stdin_eof = false;
            state.stdin_error = false;
        }
        STDOUT_FILE => state.stdout_error = false,
        STDERR_FILE => state.stderr_error = false,
        _ => return Err("_clearerr expects a standard stream".into()),
    }
    Ok(())
}

fn fwrite(cpu: &mut Unicorn<'_, RuntimeData>) -> Result<(), String> {
    let address = cpu.reg_read(RegisterARM64::X0).map_err(unicorn_error)?;
    let size = cpu.reg_read(RegisterARM64::X1).map_err(unicorn_error)?;
    let count = cpu.reg_read(RegisterARM64::X2).map_err(unicorn_error)?;
    let stream = cpu.reg_read(RegisterARM64::X3).map_err(unicorn_error)?;
    let total = size
        .checked_mul(count)
        .filter(|total| *total <= MAX_IO as u64)
        .ok_or("_fwrite buffer exceeds the 1 MiB limit")?;
    if total == 0 {
        return cpu.reg_write(RegisterARM64::X0, 0).map_err(unicorn_error);
    }
    let output = Output::from_handle(stream)?;
    validate_buffer(cpu, address, total, Prot::READ)
        .map_err(|error| format!("_fwrite: {error}"))?;
    let mut bytes = vec![0; total as usize];
    cpu.mem_read(address, &mut bytes).map_err(unicorn_error)?;
    let (written, _) = output.write_stdio(cpu, &bytes)?;
    cpu.reg_write(RegisterARM64::X0, written as u64 / size)
        .map_err(unicorn_error)
}

fn fputc(cpu: &mut Unicorn<'_, RuntimeData>) -> Result<(), String> {
    let byte = cpu.reg_read(RegisterARM64::X0).map_err(unicorn_error)? as u8;
    let stream = cpu.reg_read(RegisterARM64::X1).map_err(unicorn_error)?;
    let (_, failed) = Output::from_handle(stream)?.write_stdio(cpu, &[byte])?;
    let result = if failed { u32::MAX } else { u32::from(byte) };
    cpu.reg_write(RegisterARM64::X0, u64::from(result))
        .map_err(unicorn_error)
}

fn fputs(cpu: &mut Unicorn<'_, RuntimeData>) -> Result<(), String> {
    let address = cpu.reg_read(RegisterARM64::X0).map_err(unicorn_error)?;
    let stream = cpu.reg_read(RegisterARM64::X1).map_err(unicorn_error)?;
    let output = Output::from_handle(stream)?;
    let length = memory::c_string_length(cpu, address, MAX_IO as u64)?;
    let mut bytes = vec![0; length as usize];
    if length != 0 {
        cpu.mem_read(address, &mut bytes).map_err(unicorn_error)?;
    }
    let (_, failed) = output.write_stdio(cpu, &bytes)?;
    cpu.reg_write(
        RegisterARM64::X0,
        if failed { u64::from(u32::MAX) } else { 0 },
    )
    .map_err(unicorn_error)
}

fn fflush(cpu: &mut Unicorn<'_, RuntimeData>) -> Result<(), String> {
    let stream = cpu.reg_read(RegisterARM64::X0).map_err(unicorn_error)?;
    let failed = if stream == 0 {
        let stdout_failed = Output::Stdout.write_stdio(cpu, &[])?.1;
        let stderr_failed = Output::Stderr.write_stdio(cpu, &[])?.1;
        stdout_failed || stderr_failed
    } else {
        Output::from_handle(stream)?.write_stdio(cpu, &[])?.1
    };
    cpu.reg_write(
        RegisterARM64::X0,
        if failed { u64::from(u32::MAX) } else { 0 },
    )
    .map_err(unicorn_error)
}

fn fileno(cpu: &mut Unicorn<'_, RuntimeData>) -> Result<(), String> {
    let stream = cpu.reg_read(RegisterARM64::X0).map_err(unicorn_error)?;
    let descriptor = match stream {
        STDIN_FILE => 0,
        STDOUT_FILE => 1,
        STDERR_FILE => 2,
        _ => return errno::fail_io(cpu, errno::EBADF),
    };
    cpu.reg_write(RegisterARM64::X0, descriptor)
        .map_err(unicorn_error)
}

fn read_descriptor(cpu: &mut Unicorn<'_, RuntimeData>) -> Result<(), String> {
    let descriptor = cpu.reg_read(RegisterARM64::X0).map_err(unicorn_error)? as u32;
    if descriptor != 0 {
        return errno::fail_io(cpu, errno::EBADF);
    }
    transfer_descriptor(cpu, None)
}

fn write_descriptor(cpu: &mut Unicorn<'_, RuntimeData>) -> Result<(), String> {
    let descriptor = cpu.reg_read(RegisterARM64::X0).map_err(unicorn_error)? as u32;
    let output = match descriptor {
        1 => Output::Stdout,
        2 => Output::Stderr,
        _ => return errno::fail_io(cpu, errno::EBADF),
    };
    transfer_descriptor(cpu, Some(output))
}

fn close_descriptor(cpu: &mut Unicorn<'_, RuntimeData>) -> Result<(), String> {
    let descriptor = cpu.reg_read(RegisterARM64::X0).map_err(unicorn_error)? as u32;
    let closed = cpu
        .get_data_mut()
        .closed_descriptors
        .get_mut(descriptor as usize);
    match closed {
        Some(closed) if !*closed => {
            *closed = true;
            cpu.reg_write(RegisterARM64::X0, 0).map_err(unicorn_error)
        }
        _ => errno::fail_io(cpu, errno::EBADF),
    }
}

fn transfer_descriptor(
    cpu: &mut Unicorn<'_, RuntimeData>,
    output: Option<Output>,
) -> Result<(), String> {
    let descriptor = output.map_or(0, Output::descriptor);
    if cpu.get_data().closed_descriptors[descriptor] {
        return errno::fail_io(cpu, errno::EBADF);
    }
    let address = cpu.reg_read(RegisterARM64::X1).map_err(unicorn_error)?;
    let count = cpu.reg_read(RegisterARM64::X2).map_err(unicorn_error)?;
    if count > MAX_IO as u64 {
        return errno::fail_io(cpu, errno::EINVAL);
    }
    if count == 0 {
        return cpu.reg_write(RegisterARM64::X0, 0).map_err(unicorn_error);
    }
    let permission = if output.is_some() {
        Prot::READ
    } else {
        Prot::WRITE
    };
    if validate_buffer(cpu, address, count, permission).is_err() {
        return errno::fail_io(cpu, errno::EFAULT);
    }

    let mut bytes = vec![0; count as usize];
    let transferred = if let Some(output) = output {
        cpu.mem_read(address, &mut bytes).map_err(unicorn_error)?;
        match output.with_writer(|writer| {
            writer
                .write(&bytes)
                .and_then(|written| writer.flush().map(|()| written))
        }) {
            Ok(written) => written,
            Err(error) => return errno::fail_io(cpu, errno::from_io_error(error.kind())),
        }
    } else {
        let read = match io::stdin().lock().read(&mut bytes) {
            Ok(read) => read,
            Err(error) => return errno::fail_io(cpu, errno::from_io_error(error.kind())),
        };
        if read != 0 {
            cpu.mem_write(address, &bytes[..read])
                .map_err(unicorn_error)?;
        }
        read
    };
    cpu.reg_write(RegisterARM64::X0, transferred as u64)
        .map_err(unicorn_error)
}

impl Output {
    fn descriptor(self) -> usize {
        match self {
            Self::Stdout => 1,
            Self::Stderr => 2,
        }
    }

    fn from_handle(handle: u64) -> Result<Self, String> {
        match handle {
            STDOUT_FILE => Ok(Self::Stdout),
            STDERR_FILE => Ok(Self::Stderr),
            _ => Err("expected stdout or stderr guest stream".into()),
        }
    }

    fn with_writer<T>(self, action: impl FnOnce(&mut dyn Write) -> T) -> T {
        match self {
            Self::Stdout => action(&mut io::stdout().lock()),
            Self::Stderr => action(&mut io::stderr().lock()),
        }
    }

    fn write_stdio(
        self,
        cpu: &mut Unicorn<'_, RuntimeData>,
        bytes: &[u8],
    ) -> Result<(usize, bool), String> {
        let (written, error) = if !bytes.is_empty()
            && cpu.get_data().closed_descriptors[self.descriptor()]
        {
            (0, Some(errno::EBADF))
        } else {
            self.with_writer(|writer| {
                let mut written = 0;
                while written < bytes.len() {
                    match writer.write(&bytes[written..]) {
                        Ok(0) => return (written, Some(errno::EIO)),
                        Ok(length) => written += length,
                        Err(error) if error.kind() == io::ErrorKind::Interrupted => continue,
                        Err(error) => return (written, Some(errno::from_io_error(error.kind()))),
                    }
                }
                match writer.flush() {
                    Ok(()) => (written, None),
                    Err(error) => (0, Some(errno::from_io_error(error.kind()))),
                }
            })
        };
        if let Some(error) = error {
            match self {
                Self::Stdout => cpu.get_data_mut().stdout_error = true,
                Self::Stderr => cpu.get_data_mut().stderr_error = true,
            }
            errno::set(cpu, error)?;
        }
        Ok((written, error.is_some()))
    }
}
