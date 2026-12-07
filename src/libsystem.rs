use std::{
    collections::BTreeMap,
    io::{self, IsTerminal, Read, Write},
    sync::Arc,
};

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
const ISATTY_ADDRESS: u64 = UNSETENV_ADDRESS + 4;
const STRDUP_ADDRESS: u64 = ISATTY_ADDRESS + 4;
const STRCMP_ADDRESS: u64 = STRDUP_ADDRESS + 4;
const STRCHR_ADDRESS: u64 = STRCMP_ADDRESS + 4;
const STRRCHR_ADDRESS: u64 = STRCHR_ADDRESS + 4;
const STRCPY_ADDRESS: u64 = STRRCHR_ADDRESS + 4;
const PATHCONF_ADDRESS: u64 = STRCPY_ADDRESS + 4;
const REALPATH_EXT_ADDRESS: u64 = PATHCONF_ADDRESS + 4;
const PTHREAD_ONCE_ADDRESS: u64 = REALPATH_EXT_ADDRESS + 4;
const PTHREAD_KEY_CREATE_ADDRESS: u64 = PTHREAD_ONCE_ADDRESS + 4;
const PTHREAD_GETSPECIFIC_ADDRESS: u64 = PTHREAD_KEY_CREATE_ADDRESS + 4;
const PTHREAD_SETSPECIFIC_ADDRESS: u64 = PTHREAD_GETSPECIFIC_ADDRESS + 4;
const STRNCMP_ADDRESS: u64 = PTHREAD_SETSPECIFIC_ADDRESS + 4;
const MEMCHR_ADDRESS: u64 = STRNCMP_ADDRESS + 4;
const MEMMEM_ADDRESS: u64 = MEMCHR_ADDRESS + 4;
const VSNPRINTF_ADDRESS: u64 = MEMMEM_ADDRESS + 4;
const SNPRINTF_ADDRESS: u64 = VSNPRINTF_ADDRESS + 4;
const FGETS_ADDRESS: u64 = SNPRINTF_ADDRESS + 4;
const FCLOSE_ADDRESS: u64 = FGETS_ADDRESS + 4;
const PRINTF_ADDRESS: u64 = FCLOSE_ADDRESS + 4;
const FPRINTF_ADDRESS: u64 = PRINTF_ADDRESS + 4;
const OPEN_ADDRESS: u64 = FPRINTF_ADDRESS + 4;
const FOPEN_ADDRESS: u64 = OPEN_ADDRESS + 4;
const FDOPEN_ADDRESS: u64 = FOPEN_ADDRESS + 4;
const FSTAT_ADDRESS: u64 = FDOPEN_ADDRESS + 4;
const STAT_ADDRESS: u64 = FSTAT_ADDRESS + 4;
const RAND_ADDRESS: u64 = STAT_ADDRESS + 4;
const SRAND_ADDRESS: u64 = RAND_ADDRESS + 4;
const STRNCPY_ADDRESS: u64 = SRAND_ADDRESS + 4;
const PUTCHAR_ADDRESS: u64 = STRNCPY_ADDRESS + 4;
const STRERROR_ADDRESS: u64 = PUTCHAR_ADDRESS + 4;
const PERROR_ADDRESS: u64 = STRERROR_ADDRESS + 4;
const QSORT_ADDRESS: u64 = PERROR_ADDRESS + 4;
const QSORT_RETURN_ADDRESS: u64 = QSORT_ADDRESS + 4;
const STRPTIME_ADDRESS: u64 = QSORT_RETURN_ADDRESS + 4;
const STRFTIME_ADDRESS: u64 = STRPTIME_ADDRESS + 4;
const MKTIME_ADDRESS: u64 = STRFTIME_ADDRESS + 4;
const GMTIME_R_ADDRESS: u64 = MKTIME_ADDRESS + 4;
const LOCALTIME_R_ADDRESS: u64 = GMTIME_R_ADDRESS + 4;
const PTHREAD_CREATE_ADDRESS: u64 = LOCALTIME_R_ADDRESS + 4;
const PTHREAD_JOIN_ADDRESS: u64 = PTHREAD_CREATE_ADDRESS + 4;
pub(crate) const TIME_ZONE_BASE: u64 = WRITE_ADDRESS + 0xe00;
const TIMEGM_ADDRESS: u64 = PTHREAD_JOIN_ADDRESS + 4;
const STRSPN_ADDRESS: u64 = TIMEGM_ADDRESS + 4;
const LSEEK_ADDRESS: u64 = STRSPN_ADDRESS + 4;
const MKDIR_ADDRESS: u64 = LSEEK_ADDRESS + 4;
const UNLINK_ADDRESS: u64 = MKDIR_ADDRESS + 4;
const RENAME_ADDRESS: u64 = UNLINK_ADDRESS + 4;
pub(crate) const MATH_BASE: u64 = RENAME_ADDRESS + 4;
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
    bridges: BTreeMap<u64, Arc<dyn Fn(&mut Unicorn<'_, RuntimeData>) -> Result<(), String>>>,
    random_seed: Option<u32>,
    qsort: Vec<QsortState>,
    pub bridge_error: Option<String>,
    pub termination: Option<process::Termination>,
    pub exit_callbacks: Vec<u64>,
    pub heap: heap::Heap,
    #[cfg(feature = "memory-region-cache-trial")]
    pub(crate) memory_regions: crate::memory::RegionCache,
    pub threads: crate::threads::ThreadState,
    pub environment: crate::environment::Environment,
    #[cfg(windows)]
    pub(crate) windows_root: Option<std::rc::Rc<crate::path::WindowsRoot>>,
    pub(crate) files: crate::files::Files,
    stdin_eof: bool,
    stdin_error: bool,
    stdout_error: bool,
    stderr_error: bool,
    pub(crate) closed_descriptors: [bool; 3],
}

#[derive(Clone, Copy)]
enum Output {
    Stdout,
    Stderr,
}

type Bridge = fn(&mut Unicorn<'_, RuntimeData>) -> Result<(), String>;

#[derive(Clone, Copy)]
struct QsortState {
    base: u64,
    size: u64,
    comparator: u64,
    return_address: u64,
    phase: QsortPhase,
    heap_size: u64,
    build_root: u64,
    sift_root: u64,
    comparison: Option<QsortComparison>,
}

#[derive(Clone, Copy)]
enum QsortPhase {
    Build,
    Extract,
}

#[derive(Clone, Copy)]
enum QsortComparison {
    SelectChild { left: u64, right: u64 },
    ParentChild { parent: u64, child: u64 },
}

pub fn symbol_address(name: &[u8]) -> Option<u64> {
    match name {
        b"_open" => Some(OPEN_ADDRESS),
        b"_fopen" | b"_fopen$DARWIN_EXTSN" => Some(FOPEN_ADDRESS),
        b"_fdopen" | b"_fdopen$DARWIN_EXTSN" => Some(FDOPEN_ADDRESS),
        b"_fstat" => Some(FSTAT_ADDRESS),
        b"_stat" => Some(STAT_ADDRESS),
        b"_lseek" => Some(LSEEK_ADDRESS),
        b"_mkdir" => Some(MKDIR_ADDRESS),
        b"_unlink" => Some(UNLINK_ADDRESS),
        b"_rename" => Some(RENAME_ADDRESS),
        b"_rand" => Some(RAND_ADDRESS),
        b"_srand" => Some(SRAND_ADDRESS),
        b"_strncpy" => Some(STRNCPY_ADDRESS),
        b"_putchar" => Some(PUTCHAR_ADDRESS),
        b"_strerror" => Some(STRERROR_ADDRESS),
        b"_perror" => Some(PERROR_ADDRESS),
        b"_qsort" => Some(QSORT_ADDRESS),
        b"_strptime" => Some(STRPTIME_ADDRESS),
        b"_strftime" => Some(STRFTIME_ADDRESS),
        b"_mktime" => Some(MKTIME_ADDRESS),
        b"_timegm" => Some(TIMEGM_ADDRESS),
        b"_strspn" => Some(STRSPN_ADDRESS),
        b"_gmtime_r" => Some(GMTIME_R_ADDRESS),
        b"_localtime_r" => Some(LOCALTIME_R_ADDRESS),
        b"_pthread_create" => Some(PTHREAD_CREATE_ADDRESS),
        b"_pthread_join" => Some(PTHREAD_JOIN_ADDRESS),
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
        b"_isatty" => Some(ISATTY_ADDRESS),
        b"_strdup" => Some(STRDUP_ADDRESS),
        b"_strcmp" => Some(STRCMP_ADDRESS),
        b"_strchr" => Some(STRCHR_ADDRESS),
        b"_strrchr" => Some(STRRCHR_ADDRESS),
        b"_strcpy" => Some(STRCPY_ADDRESS),
        b"_pathconf" => Some(PATHCONF_ADDRESS),
        b"_realpath$DARWIN_EXTSN" => Some(REALPATH_EXT_ADDRESS),
        b"_pthread_once" => Some(PTHREAD_ONCE_ADDRESS),
        b"_pthread_key_create" => Some(PTHREAD_KEY_CREATE_ADDRESS),
        b"_pthread_getspecific" => Some(PTHREAD_GETSPECIFIC_ADDRESS),
        b"_pthread_setspecific" => Some(PTHREAD_SETSPECIFIC_ADDRESS),
        b"_strncmp" => Some(STRNCMP_ADDRESS),
        b"_memchr" => Some(MEMCHR_ADDRESS),
        b"_memmem" => Some(MEMMEM_ADDRESS),
        b"_vsnprintf" => Some(VSNPRINTF_ADDRESS),
        b"_snprintf" => Some(SNPRINTF_ADDRESS),
        b"_fgets" => Some(FGETS_ADDRESS),
        b"_fclose" => Some(FCLOSE_ADDRESS),
        b"_printf" => Some(PRINTF_ADDRESS),
        b"_fprintf" => Some(FPRINTF_ADDRESS),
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
    let bridges: [(u64, Bridge); 82] = [
        (OPEN_ADDRESS, crate::files::open),
        (FOPEN_ADDRESS, crate::files::fopen),
        (FDOPEN_ADDRESS, crate::files::fdopen),
        (FSTAT_ADDRESS, crate::files::fstat),
        (STAT_ADDRESS, crate::files::stat),
        (LSEEK_ADDRESS, crate::files::lseek),
        (MKDIR_ADDRESS, crate::files::mkdir),
        (UNLINK_ADDRESS, crate::files::unlink),
        (RENAME_ADDRESS, crate::files::rename),
        (RAND_ADDRESS, rand),
        (SRAND_ADDRESS, srand),
        (STRNCPY_ADDRESS, strncpy),
        (PUTCHAR_ADDRESS, putchar),
        (STRERROR_ADDRESS, strerror),
        (PERROR_ADDRESS, perror),
        (QSORT_ADDRESS, qsort),
        (STRPTIME_ADDRESS, crate::time::strptime),
        (STRFTIME_ADDRESS, crate::time::strftime),
        (MKTIME_ADDRESS, crate::time::mktime),
        (TIMEGM_ADDRESS, crate::time::timegm),
        (STRSPN_ADDRESS, memory::string_span),
        (GMTIME_R_ADDRESS, crate::time::gmtime_r),
        (LOCALTIME_R_ADDRESS, crate::time::localtime_r),
        (PTHREAD_CREATE_ADDRESS, crate::threads::create),
        (PTHREAD_JOIN_ADDRESS, crate::threads::join),
        (FPRINTF_ADDRESS, crate::format::fprintf),
        (PRINTF_ADDRESS, crate::format::printf),
        (FCLOSE_ADDRESS, fclose),
        (FGETS_ADDRESS, fgets),
        (SNPRINTF_ADDRESS, crate::format::snprintf),
        (VSNPRINTF_ADDRESS, crate::format::vsnprintf),
        (MEMMEM_ADDRESS, memory::find_subslice),
        (MEMCHR_ADDRESS, memory::find_byte),
        (STRNCMP_ADDRESS, memory::compare_string_prefix),
        (PTHREAD_SETSPECIFIC_ADDRESS, crate::threads::set_specific),
        (PTHREAD_GETSPECIFIC_ADDRESS, crate::threads::get_specific),
        (PTHREAD_KEY_CREATE_ADDRESS, crate::threads::key_create),
        (PTHREAD_ONCE_ADDRESS, crate::threads::once),
        (REALPATH_EXT_ADDRESS, crate::path::realpath),
        (PATHCONF_ADDRESS, crate::path::pathconf),
        (STRCPY_ADDRESS, memory::copy_string),
        (STRRCHR_ADDRESS, |cpu| memory::find_string_byte(cpu, true)),
        (STRCHR_ADDRESS, |cpu| memory::find_string_byte(cpu, false)),
        (STRCMP_ADDRESS, memory::compare_strings),
        (STRDUP_ADDRESS, memory::duplicate_string),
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
        (ISATTY_ADDRESS, isatty),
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
    install_qsort_return(cpu)?;
    crate::time::install(cpu)?;
    math::install(cpu)?;
    install_bridge_dispatch(cpu)?;
    crate::threads::install(cpu, WRITE_ADDRESS + 0xf00)?;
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
    cpu.get_data_mut().bridges.insert(address, Arc::new(bridge));
    Ok(())
}

fn install_bridge_dispatch(cpu: &mut Unicorn<'_, RuntimeData>) -> Result<(), String> {
    cpu.add_code_hook(
        WRITE_ADDRESS,
        WRITE_ADDRESS + PAGE_SIZE - 1,
        |cpu, address, _| {
            diagnostic_scope!("bridge.dispatch", "bridge");
            let Some(bridge) = cpu.get_data().bridges.get(&address).cloned() else {
                return;
            };
            if let Err(error) = bridge(cpu) {
                diagnostic_scope!("bridge.terminate_error", "bridge");
                cpu.get_data_mut().bridge_error = Some(error);
                let _ = cpu.emu_stop();
            }
        },
    )
    .map_err(unicorn_error)?;
    Ok(())
}

fn install_qsort_return(cpu: &mut Unicorn<'_, RuntimeData>) -> Result<(), String> {
    cpu.mem_write(QSORT_RETURN_ADDRESS, &ARM64_RET)
        .map_err(unicorn_error)?;
    cpu.get_data_mut()
        .bridges
        .insert(QSORT_RETURN_ADDRESS, Arc::new(qsort_return));
    Ok(())
}

fn qsort(cpu: &mut Unicorn<'_, RuntimeData>) -> Result<(), String> {
    diagnostic_scope!("qsort.start", "bridge");
    let base = cpu.reg_read(RegisterARM64::X0).map_err(unicorn_error)?;
    let count = cpu.reg_read(RegisterARM64::X1).map_err(unicorn_error)?;
    let size = cpu.reg_read(RegisterARM64::X2).map_err(unicorn_error)?;
    let comparator = cpu.reg_read(RegisterARM64::X3).map_err(unicorn_error)?;
    let return_address = cpu.reg_read(RegisterARM64::LR).map_err(unicorn_error)?;

    if count <= 1 || size == 0 {
        return Ok(());
    }
    let total_size = count
        .checked_mul(size)
        .ok_or("_qsort array size overflows")?;
    validate_buffer(cpu, base, total_size, Prot::READ)?;
    validate_buffer(cpu, base, total_size, Prot::WRITE)?;
    validate_buffer(cpu, comparator, 4, Prot::EXEC)?;

    let build_root = count / 2 - 1;
    cpu.get_data_mut().qsort.push(QsortState {
        base,
        size,
        comparator,
        return_address,
        phase: QsortPhase::Build,
        heap_size: count,
        build_root,
        sift_root: build_root,
        comparison: None,
    });
    qsort_continue_sift(cpu)
}

fn qsort_schedule(
    cpu: &mut Unicorn<'_, RuntimeData>,
    left: u64,
    right: u64,
    comparison: QsortComparison,
) -> Result<(), String> {
    let state = cpu
        .get_data_mut()
        .qsort
        .last_mut()
        .ok_or("_qsort comparator state is missing")?;
    let left_address = qsort_element_address(state, left)?;
    let right_address = qsort_element_address(state, right)?;
    state.comparison = Some(comparison);
    let comparator = state.comparator;

    cpu.reg_write(RegisterARM64::X0, left_address)
        .map_err(unicorn_error)?;
    cpu.reg_write(RegisterARM64::X1, right_address)
        .map_err(unicorn_error)?;
    cpu.reg_write(RegisterARM64::LR, QSORT_RETURN_ADDRESS)
        .map_err(unicorn_error)?;
    cpu.reg_write(RegisterARM64::PC, comparator)
        .map_err(unicorn_error)
}

fn qsort_element_address(state: &QsortState, index: u64) -> Result<u64, String> {
    state
        .base
        .checked_add(
            index
                .checked_mul(state.size)
                .ok_or("_qsort element offset overflows")?,
        )
        .ok_or_else(|| "_qsort element address overflows".into())
}

fn qsort_continue_sift(cpu: &mut Unicorn<'_, RuntimeData>) -> Result<(), String> {
    let state = cpu
        .get_data()
        .qsort
        .last()
        .copied()
        .ok_or("_qsort comparator state is missing")?;
    let left_child = state
        .sift_root
        .checked_mul(2)
        .and_then(|index| index.checked_add(1))
        .ok_or("_qsort child index overflows")?;
    if left_child >= state.heap_size {
        return qsort_finish_sift(cpu);
    }
    let right_child = left_child + 1;
    if right_child < state.heap_size {
        qsort_schedule(
            cpu,
            left_child,
            right_child,
            QsortComparison::SelectChild {
                left: left_child,
                right: right_child,
            },
        )
    } else {
        qsort_schedule(
            cpu,
            state.sift_root,
            left_child,
            QsortComparison::ParentChild {
                parent: state.sift_root,
                child: left_child,
            },
        )
    }
}

fn qsort_return(cpu: &mut Unicorn<'_, RuntimeData>) -> Result<(), String> {
    diagnostic_scope!("qsort.continue", "bridge");
    let result = cpu.reg_read(RegisterARM64::X0).map_err(unicorn_error)? as i32;
    let comparison = cpu
        .get_data_mut()
        .qsort
        .last_mut()
        .and_then(|state| state.comparison.take())
        .ok_or("_qsort returned without a pending comparison")?;

    match comparison {
        QsortComparison::SelectChild { left, right } => {
            let state = cpu
                .get_data()
                .qsort
                .last()
                .copied()
                .ok_or("_qsort comparator state is missing")?;
            let child = if result > 0 { left } else { right };
            qsort_schedule(
                cpu,
                state.sift_root,
                child,
                QsortComparison::ParentChild {
                    parent: state.sift_root,
                    child,
                },
            )
        }
        QsortComparison::ParentChild { parent, child } => {
            if result < 0 {
                qsort_swap(cpu, parent, child)?;
                cpu.get_data_mut()
                    .qsort
                    .last_mut()
                    .ok_or("_qsort comparator state is missing")?
                    .sift_root = child;
                qsort_continue_sift(cpu)
            } else {
                qsort_finish_sift(cpu)
            }
        }
    }
}

fn qsort_swap(cpu: &mut Unicorn<'_, RuntimeData>, left: u64, right: u64) -> Result<(), String> {
    let state = cpu
        .get_data()
        .qsort
        .last()
        .copied()
        .ok_or("_qsort comparator state is missing")?;
    let left_address = qsort_element_address(&state, left)?;
    let right_address = qsort_element_address(&state, right)?;
    let mut left_bytes = vec![0; state.size as usize];
    let mut right_bytes = vec![0; state.size as usize];
    cpu.mem_read(left_address, &mut left_bytes)
        .map_err(unicorn_error)?;
    cpu.mem_read(right_address, &mut right_bytes)
        .map_err(unicorn_error)?;
    cpu.mem_write(left_address, &right_bytes)
        .map_err(unicorn_error)?;
    cpu.mem_write(right_address, &left_bytes)
        .map_err(unicorn_error)
}

fn qsort_finish_sift(cpu: &mut Unicorn<'_, RuntimeData>) -> Result<(), String> {
    let state = cpu
        .get_data()
        .qsort
        .last()
        .copied()
        .ok_or("_qsort comparator state is missing")?;
    match state.phase {
        QsortPhase::Build if state.build_root != 0 => {
            let state = cpu
                .get_data_mut()
                .qsort
                .last_mut()
                .ok_or("_qsort comparator state is missing")?;
            state.build_root -= 1;
            state.sift_root = state.build_root;
            qsort_continue_sift(cpu)
        }
        QsortPhase::Build => {
            cpu.get_data_mut()
                .qsort
                .last_mut()
                .ok_or("_qsort comparator state is missing")?
                .phase = QsortPhase::Extract;
            qsort_extract_max(cpu)
        }
        QsortPhase::Extract => qsort_extract_max(cpu),
    }
}

fn qsort_extract_max(cpu: &mut Unicorn<'_, RuntimeData>) -> Result<(), String> {
    let state = cpu
        .get_data()
        .qsort
        .last()
        .copied()
        .ok_or("_qsort comparator state is missing")?;
    if state.heap_size <= 1 {
        let return_address = cpu
            .get_data_mut()
            .qsort
            .pop()
            .ok_or("_qsort comparator state is missing")?
            .return_address;
        return cpu
            .reg_write(RegisterARM64::PC, return_address)
            .map_err(unicorn_error);
    }

    qsort_swap(cpu, 0, state.heap_size - 1)?;
    let state = cpu
        .get_data_mut()
        .qsort
        .last_mut()
        .ok_or("_qsort comparator state is missing")?;
    state.heap_size -= 1;
    state.sift_root = 0;
    qsort_continue_sift(cpu)
}

fn getc(cpu: &mut Unicorn<'_, RuntimeData>) -> Result<(), String> {
    let stream = cpu.reg_read(RegisterARM64::X0).map_err(unicorn_error)?;
    let mut byte = [0];
    let read = read_stdio(cpu, stream, &mut byte)?;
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
    validate_buffer(cpu, address, total, Prot::WRITE)
        .map_err(|error| format!("_fread: {error}"))?;
    let mut bytes = vec![0; total as usize];
    let read = read_stdio(cpu, stream, &mut bytes)?;
    if read != 0 {
        cpu.mem_write(address, &bytes[..read])
            .map_err(unicorn_error)?;
    }
    cpu.reg_write(RegisterARM64::X0, read as u64 / size)
        .map_err(unicorn_error)
}

fn read_stdio(
    cpu: &mut Unicorn<'_, RuntimeData>,
    stream: u64,
    bytes: &mut [u8],
) -> Result<usize, String> {
    if stream != STDIN_FILE {
        let Some(file) = cpu.get_data_mut().files.stream_mut(stream) else {
            errno::set(cpu, errno::EBADF)?;
            return Ok(0);
        };
        let (transferred, error) = file.read_stdio(bytes);
        if let Some(error) = error {
            errno::set(cpu, error)?;
        }
        return Ok(transferred);
    }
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
    let eof = stream_eof(cpu.get_data(), stream);
    cpu.reg_write(RegisterARM64::X0, u64::from(eof))
        .map_err(unicorn_error)
}

fn stream_eof(state: &RuntimeData, stream: u64) -> bool {
    match stream {
        STDIN_FILE => state.stdin_eof,
        STDOUT_FILE | STDERR_FILE => false,
        _ => state.files.stream(stream).is_some_and(|file| file.eof),
    }
}

fn ferror(cpu: &mut Unicorn<'_, RuntimeData>) -> Result<(), String> {
    let stream = cpu.reg_read(RegisterARM64::X0).map_err(unicorn_error)?;
    let error = match stream {
        STDIN_FILE => cpu.get_data().stdin_error,
        STDOUT_FILE => cpu.get_data().stdout_error,
        STDERR_FILE => cpu.get_data().stderr_error,
        _ => cpu
            .get_data()
            .files
            .stream(stream)
            .is_some_and(|file| file.error),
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
        _ => {
            if let Some(file) = state.files.stream_mut(stream) {
                file.eof = false;
                file.error = false;
            }
        }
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
    validate_buffer(cpu, address, total, Prot::READ)
        .map_err(|error| format!("_fwrite: {error}"))?;
    let mut bytes = vec![0; total as usize];
    cpu.mem_read(address, &mut bytes).map_err(unicorn_error)?;
    let (written, _) = write_stream(cpu, stream, &bytes)?;
    cpu.reg_write(RegisterARM64::X0, written as u64 / size)
        .map_err(unicorn_error)
}

fn fputc(cpu: &mut Unicorn<'_, RuntimeData>) -> Result<(), String> {
    let byte = cpu.reg_read(RegisterARM64::X0).map_err(unicorn_error)? as u8;
    let stream = cpu.reg_read(RegisterARM64::X1).map_err(unicorn_error)?;
    let (_, failed) = write_stream(cpu, stream, &[byte])?;
    let result = if failed { u32::MAX } else { u32::from(byte) };
    cpu.reg_write(RegisterARM64::X0, u64::from(result))
        .map_err(unicorn_error)
}

fn fputs(cpu: &mut Unicorn<'_, RuntimeData>) -> Result<(), String> {
    let address = cpu.reg_read(RegisterARM64::X0).map_err(unicorn_error)?;
    let stream = cpu.reg_read(RegisterARM64::X1).map_err(unicorn_error)?;
    let length = memory::c_string_length(cpu, address, MAX_IO as u64)?;
    let mut bytes = vec![0; length as usize];
    if length != 0 {
        cpu.mem_read(address, &mut bytes).map_err(unicorn_error)?;
    }
    let (_, failed) = write_stream(cpu, stream, &bytes)?;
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
        write_stream(cpu, stream, &[])?.1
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
        _ => match cpu.get_data().files.stream_descriptor(stream) {
            Some(descriptor) => u64::from(descriptor),
            None => return errno::fail_io(cpu, errno::EBADF),
        },
    };
    cpu.reg_write(RegisterARM64::X0, descriptor)
        .map_err(unicorn_error)
}

fn read_descriptor(cpu: &mut Unicorn<'_, RuntimeData>) -> Result<(), String> {
    let descriptor = cpu.reg_read(RegisterARM64::X0).map_err(unicorn_error)? as u32;
    if descriptor != 0 && !cpu.get_data().files.can_access(descriptor, false) {
        return errno::fail_io(cpu, errno::EBADF);
    }
    transfer_descriptor(cpu, descriptor as usize, None, false)
}

fn write_descriptor(cpu: &mut Unicorn<'_, RuntimeData>) -> Result<(), String> {
    let descriptor = cpu.reg_read(RegisterARM64::X0).map_err(unicorn_error)? as u32;
    let output = match descriptor {
        1 => Some(Output::Stdout),
        2 => Some(Output::Stderr),
        _ if cpu.get_data().files.can_access(descriptor, true) => None,
        _ => return errno::fail_io(cpu, errno::EBADF),
    };
    transfer_descriptor(cpu, descriptor as usize, output, true)
}

fn close_descriptor(cpu: &mut Unicorn<'_, RuntimeData>) -> Result<(), String> {
    let descriptor = cpu.reg_read(RegisterARM64::X0).map_err(unicorn_error)? as u32;
    close_fd(cpu, descriptor)
}

fn close_fd(cpu: &mut Unicorn<'_, RuntimeData>, descriptor: u32) -> Result<(), String> {
    if cpu.get_data_mut().files.close(descriptor) {
        return cpu.reg_write(RegisterARM64::X0, 0).map_err(unicorn_error);
    }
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
    descriptor: usize,
    output: Option<Output>,
    writing: bool,
) -> Result<(), String> {
    if cpu.get_data().closed_descriptors.get(descriptor) == Some(&true) {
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
    let permission = if writing { Prot::READ } else { Prot::WRITE };
    if validate_buffer(cpu, address, count, permission).is_err() {
        return errno::fail_io(cpu, errno::EFAULT);
    }

    let mut bytes = vec![0; count as usize];
    let transferred = if writing {
        cpu.mem_read(address, &mut bytes).map_err(unicorn_error)?;
        let result = match output {
            Some(output) => output.with_writer(|writer| {
                writer
                    .write(&bytes)
                    .and_then(|written| writer.flush().map(|()| written))
            }),
            None => cpu.get_data_mut().files.write(descriptor as u32, &bytes),
        };
        match result {
            Ok(written) => written,
            Err(error) => return errno::fail_io(cpu, errno::from_io_error(error.kind())),
        }
    } else {
        let result = if descriptor == 0 {
            io::stdin().lock().read(&mut bytes)
        } else {
            cpu.get_data_mut().files.read(descriptor as u32, &mut bytes)
        };
        let read = match result {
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
        diagnostic_scope!("host_io.output", "host_io");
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

fn isatty(cpu: &mut Unicorn<'_, RuntimeData>) -> Result<(), String> {
    let fd = cpu.reg_read(RegisterARM64::X0).map_err(unicorn_error)? as u32 as usize;
    let is_terminal = match cpu.get_data().closed_descriptors.get(fd) {
        Some(false) => match fd {
            0 => io::stdin().is_terminal(),
            1 => io::stdout().is_terminal(),
            _ => io::stderr().is_terminal(),
        },
        _ => {
            errno::set(cpu, errno::EBADF)?;
            return cpu.reg_write(RegisterARM64::X0, 0).map_err(unicorn_error);
        }
    };
    if !is_terminal {
        errno::set(cpu, 25)?; // Darwin ENOTTY.
    }
    cpu.reg_write(RegisterARM64::X0, u64::from(is_terminal))
        .map_err(unicorn_error)
}

fn fgets(cpu: &mut Unicorn<'_, RuntimeData>) -> Result<(), String> {
    use RegisterARM64::{X0, X1, X2};
    let address = cpu.reg_read(X0).map_err(unicorn_error)?;
    let capacity = cpu.reg_read(X1).map_err(unicorn_error)? as i32;
    let stream = cpu.reg_read(X2).map_err(unicorn_error)?;
    if capacity <= 0 {
        return cpu.reg_write(X0, 0).map_err(unicorn_error);
    }
    let capacity = capacity as usize;
    if capacity > MAX_IO {
        return Err("_fgets buffer exceeds the 1 MiB limit".into());
    }
    validate_buffer(cpu, address, capacity as u64, Prot::WRITE)?;
    let mut line = Vec::new();
    let mut byte = [0];
    while line.len() + 1 < capacity {
        if read_stdio(cpu, stream, &mut byte)? == 0 {
            if line.is_empty() || !stream_eof(cpu.get_data(), stream) {
                return cpu.reg_write(X0, 0).map_err(unicorn_error);
            }
            break;
        }
        line.push(byte[0]);
        if byte[0] == b'\n' {
            break;
        }
    }
    line.push(0);
    cpu.mem_write(address, &line).map_err(unicorn_error)?;
    Ok(())
}

fn fclose(cpu: &mut Unicorn<'_, RuntimeData>) -> Result<(), String> {
    use RegisterARM64::X0;
    let stream = cpu.reg_read(X0).map_err(unicorn_error)?;
    let descriptor = match stream {
        STDIN_FILE => 0,
        STDOUT_FILE => 1,
        STDERR_FILE => 2,
        _ => match cpu.get_data().files.stream_descriptor(stream) {
            Some(descriptor) => descriptor,
            None => return errno::fail_io(cpu, errno::EBADF),
        },
    };
    close_fd(cpu, descriptor)
}

pub(crate) fn write_formatted(
    cpu: &mut Unicorn<'_, RuntimeData>,
    stream: Option<u64>,
    bytes: &[u8],
) -> Result<(), String> {
    let (count, failed) = write_stream(cpu, stream.unwrap_or(STDOUT_FILE), bytes)?;
    let result = if failed {
        u64::from(u32::MAX)
    } else {
        count as u64
    };
    cpu.reg_write(RegisterARM64::X0, result)
        .map_err(unicorn_error)
}

fn write_stream(
    cpu: &mut Unicorn<'_, RuntimeData>,
    handle: u64,
    bytes: &[u8],
) -> Result<(usize, bool), String> {
    if let Ok(output) = Output::from_handle(handle) {
        return output.write_stdio(cpu, bytes);
    }
    let (written, error) = match cpu.get_data_mut().files.stream_mut(handle) {
        Some(file) => file.write_stdio(bytes),
        None => (0, Some(errno::EBADF)),
    };
    if let Some(error) = error {
        errno::set(cpu, error)?;
    }
    Ok((written, error.is_some()))
}

fn rand(cpu: &mut Unicorn<'_, RuntimeData>) -> Result<(), String> {
    // Darwin libc uses Park–Miller with a default seed of one.
    let seed = match cpu.get_data().random_seed {
        None => 1,
        Some(0) => 123_459_876,
        Some(seed) => u64::from(seed),
    };
    let next = (seed * 16_807) % 0x7fff_ffff;
    cpu.get_data_mut().random_seed = Some(next as u32);
    cpu.reg_write(RegisterARM64::X0, next)
        .map_err(unicorn_error)
}

fn srand(cpu: &mut Unicorn<'_, RuntimeData>) -> Result<(), String> {
    let seed = cpu.reg_read(RegisterARM64::X0).map_err(unicorn_error)? as u32;
    cpu.get_data_mut().random_seed = Some(seed);
    Ok(())
}

fn strncpy(cpu: &mut Unicorn<'_, RuntimeData>) -> Result<(), String> {
    let destination = cpu.reg_read(RegisterARM64::X0).map_err(unicorn_error)?;
    let source = cpu.reg_read(RegisterARM64::X1).map_err(unicorn_error)?;
    let count = cpu.reg_read(RegisterARM64::X2).map_err(unicorn_error)?;
    if count > 64 * 1024 * 1024 {
        return Err("_strncpy count exceeds the 64 MiB limit".into());
    }
    validate_buffer(cpu, destination, count, Prot::WRITE)?;
    let mut bytes = Vec::with_capacity(count as usize);
    let mut terminated = false;
    for offset in 0..count {
        let byte = if terminated {
            0
        } else {
            let address = source
                .checked_add(offset)
                .ok_or("_strncpy source address overflows")?;
            let byte = memory::read_byte(cpu, address)?;
            terminated = byte == 0;
            byte
        };
        bytes.push(byte);
    }
    if count != 0 {
        cpu.mem_write(destination, &bytes).map_err(unicorn_error)?;
    }
    cpu.reg_write(RegisterARM64::X0, destination)
        .map_err(unicorn_error)
}

fn putchar(cpu: &mut Unicorn<'_, RuntimeData>) -> Result<(), String> {
    let byte = cpu.reg_read(RegisterARM64::X0).map_err(unicorn_error)? as u8;
    let (written, failed) = Output::Stdout.write_stdio(cpu, &[byte])?;
    cpu.reg_write(
        RegisterARM64::X0,
        if failed || written != 1 {
            u64::from(u32::MAX)
        } else {
            u64::from(byte)
        },
    )
    .map_err(unicorn_error)
}

fn strerror(cpu: &mut Unicorn<'_, RuntimeData>) -> Result<(), String> {
    let number = cpu.reg_read(RegisterARM64::X0).map_err(unicorn_error)? as i32;
    let message = errno::message(number);
    let address = heap::allocate(cpu, message.len() as u64 + 1)?;
    if address == 0 {
        return cpu.reg_write(RegisterARM64::X0, 0).map_err(unicorn_error);
    }
    cpu.mem_write(address, &message).map_err(unicorn_error)?;
    cpu.mem_write(address + message.len() as u64, &[0])
        .map_err(unicorn_error)?;
    cpu.reg_write(RegisterARM64::X0, address)
        .map_err(unicorn_error)
}

fn perror(cpu: &mut Unicorn<'_, RuntimeData>) -> Result<(), String> {
    let prefix_address = cpu.reg_read(RegisterARM64::X0).map_err(unicorn_error)?;
    let number = errno::get(cpu)?;
    let mut output = Vec::new();
    if prefix_address != 0 {
        let prefix = memory::read_string(cpu, prefix_address)?;
        if prefix.len() > 1 {
            output.extend_from_slice(&prefix[..prefix.len() - 1]);
            output.extend_from_slice(b": ");
        }
    }
    output.extend_from_slice(&errno::message(number));
    output.push(b'\n');
    Output::Stderr.write_stdio(cpu, &output)?;
    cpu.reg_write(RegisterARM64::X0, 0).map_err(unicorn_error)
}
