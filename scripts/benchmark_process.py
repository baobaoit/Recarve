"""Fresh-process timing and peak-memory adapters for jq benchmarks."""

from __future__ import annotations

from dataclasses import dataclass
import os
from pathlib import Path
import signal
import subprocess
import ctypes
from ctypes import wintypes
import time


@dataclass(frozen=True)
class ProcessSample:
    duration_ns: int
    exit_status: int | None
    status: str
    peak_memory_bytes: int | None
    memory_metric: str | None
    raw_memory_value: int | None
    conversion_rule: str | None
    stdout_path: Path
    stderr_path: Path
    error: str | None = None


def _memory_value(raw: int) -> tuple[int, str, str]:
    if sys_platform() == "darwin":
        return raw, "peak_resident_bytes", "ru_maxrss bytes on macOS"
    if sys_platform() == "linux":
        return raw * 1024, "peak_resident_bytes", "ru_maxrss KiB multiplied by 1024 on Linux"
    raise OSError(f"wait4 peak-memory conversion is unsupported on {sys_platform()}")


def sys_platform() -> str:
    import sys
    return sys.platform


def run_posix(
    command: list[str], *, cwd: Path, env: dict[str, str], stdin_path: Path | None,
    stdout_path: Path, stderr_path: Path, timeout_seconds: float,
) -> ProcessSample:
    """Run one argv directly; own wait4, timeout cleanup and child peak RSS."""
    if os.name == "nt" or not hasattr(os, "fork") or not hasattr(os, "wait4"):
        raise OSError("POSIX wait4 process adapter is unavailable on this host")
    if not command or timeout_seconds <= 0:
        raise ValueError("command and positive timeout are required")
    stdout_path.parent.mkdir(parents=True, exist_ok=True)
    stderr_path.parent.mkdir(parents=True, exist_ok=True)
    started = time.perf_counter_ns()
    pid = os.fork()
    if pid == 0:
        try:
            os.setsid()
            fd_in = os.open(stdin_path, os.O_RDONLY) if stdin_path else os.open(os.devnull, os.O_RDONLY)
            fd_out = os.open(stdout_path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o666)
            fd_err = os.open(stderr_path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o666)
            os.dup2(fd_in, 0)
            os.dup2(fd_out, 1)
            os.dup2(fd_err, 2)
            for fd in (fd_in, fd_out, fd_err):
                if fd > 2:
                    os.close(fd)
            os.chdir(cwd)
            os.execvpe(command[0], command, env)
        except BaseException as error:
            try:
                os.write(2, f"benchmark child launch failed: {error}\n".encode())
            finally:
                os._exit(127)
    deadline = time.monotonic() + timeout_seconds
    status_code: int | None = None
    usage = None
    timed_out = False
    try:
        while True:
            waited, status, usage = os.wait4(pid, os.WNOHANG)
            if waited == pid:
                status_code = os.waitstatus_to_exitcode(status)
                break
            if time.monotonic() >= deadline:
                timed_out = True
                try:
                    os.killpg(pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass
                _, status, usage = os.wait4(pid, 0)
                status_code = os.waitstatus_to_exitcode(status)
                break
            time.sleep(min(0.01, max(0.001, deadline - time.monotonic())))
    except BaseException:
        try:
            os.killpg(pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
        try:
            os.wait4(pid, 0)
        except ChildProcessError:
            pass
        raise
    duration = time.perf_counter_ns() - started
    raw = int(usage.ru_maxrss) if usage is not None else None
    try:
        peak, metric, conversion = _memory_value(raw) if raw is not None else (None, None, None)
        metric_error = None
    except OSError as error:
        peak, metric, conversion, metric_error = None, None, None, str(error)
    status = "timeout" if timed_out else ("launch_error" if status_code == 127 else "completed")
    return ProcessSample(duration, status_code, status, peak, metric, raw, conversion, stdout_path, stderr_path, metric_error)


def _windows_kernel32():
    if os.name != "nt":
        raise OSError("Windows process adapter is unavailable on this host")
    return ctypes.WinDLL("kernel32", use_last_error=True)


def _win_error(operation: str) -> OSError:
    code = ctypes.get_last_error()
    return OSError(code, f"{operation} failed: {ctypes.FormatError(code).strip()}")


def _set_signature(function, restype, argtypes) -> None:
    function.restype = restype
    function.argtypes = argtypes


def _windows_types():
    """Declare the Win32 structures locally so this module imports on POSIX."""
    class SECURITY_ATTRIBUTES(ctypes.Structure):
        _fields_ = [("nLength", wintypes.DWORD), ("lpSecurityDescriptor", wintypes.LPVOID),
                    ("bInheritHandle", wintypes.BOOL)]

    class STARTUPINFO(ctypes.Structure):
        _fields_ = [("cb", wintypes.DWORD), ("lpReserved", wintypes.LPWSTR),
                    ("lpDesktop", wintypes.LPWSTR), ("lpTitle", wintypes.LPWSTR),
                    ("dwX", wintypes.DWORD), ("dwY", wintypes.DWORD),
                    ("dwXSize", wintypes.DWORD), ("dwYSize", wintypes.DWORD),
                    ("dwXCountChars", wintypes.DWORD), ("dwYCountChars", wintypes.DWORD),
                    ("dwFillAttribute", wintypes.DWORD), ("dwFlags", wintypes.DWORD),
                    ("wShowWindow", wintypes.WORD), ("cbReserved2", wintypes.WORD),
                    ("lpReserved2", ctypes.POINTER(ctypes.c_ubyte)),
                    ("hStdInput", wintypes.HANDLE), ("hStdOutput", wintypes.HANDLE),
                    ("hStdError", wintypes.HANDLE)]

    class STARTUPINFOEX(ctypes.Structure):
        _fields_ = [("StartupInfo", STARTUPINFO), ("lpAttributeList", wintypes.LPVOID)]

    class PROCESS_INFORMATION(ctypes.Structure):
        _fields_ = [("hProcess", wintypes.HANDLE), ("hThread", wintypes.HANDLE),
                    ("dwProcessId", wintypes.DWORD), ("dwThreadId", wintypes.DWORD)]

    class JOBOBJECT_BASIC_ACCOUNTING_INFORMATION(ctypes.Structure):
        _fields_ = [("TotalUserTime", ctypes.c_int64), ("TotalKernelTime", ctypes.c_int64),
                    ("ThisPeriodTotalUserTime", ctypes.c_int64),
                    ("ThisPeriodTotalKernelTime", ctypes.c_int64),
                    ("TotalPageFaultCount", wintypes.DWORD),
                    ("TotalProcesses", wintypes.DWORD), ("ActiveProcesses", wintypes.DWORD),
                    ("TotalTerminatedProcesses", wintypes.DWORD),
                    ("_padding", wintypes.DWORD), ("TotalPageFileBytes", ctypes.c_size_t),
                    ("TotalBytes", ctypes.c_size_t), ("PeakPageFileBytes", ctypes.c_size_t),
                    ("PeakBytes", ctypes.c_size_t)]

    class JOBOBJECT_BASIC_LIMIT_INFORMATION(ctypes.Structure):
        _fields_ = [("PerProcessUserTimeLimit", ctypes.c_int64),
                    ("PerJobUserTimeLimit", ctypes.c_int64), ("LimitFlags", wintypes.DWORD),
                    ("MinimumWorkingSetSize", ctypes.c_size_t),
                    ("MaximumWorkingSetSize", ctypes.c_size_t),
                    ("ActiveProcessLimit", wintypes.DWORD), ("Affinity", ctypes.c_size_t),
                    ("PriorityClass", wintypes.DWORD), ("SchedulingClass", wintypes.DWORD)]

    class IO_COUNTERS(ctypes.Structure):
        _fields_ = [(name, ctypes.c_uint64) for name in
                    ("ReadOperationCount", "WriteOperationCount", "OtherOperationCount",
                     "ReadTransferCount", "WriteTransferCount", "OtherTransferCount")]

    class JOBOBJECT_EXTENDED_LIMIT_INFORMATION(ctypes.Structure):
        _fields_ = [("BasicLimitInformation", JOBOBJECT_BASIC_LIMIT_INFORMATION),
                    ("IoInfo", IO_COUNTERS), ("ProcessMemoryLimit", ctypes.c_size_t),
                    ("JobMemoryLimit", ctypes.c_size_t), ("PeakProcessMemoryUsed", ctypes.c_size_t),
                    ("PeakJobMemoryUsed", ctypes.c_size_t)]

    return (SECURITY_ATTRIBUTES, STARTUPINFOEX, PROCESS_INFORMATION,
            JOBOBJECT_EXTENDED_LIMIT_INFORMATION)


def _win_assign_process_to_job(kernel32, job, process) -> None:
    if not kernel32.AssignProcessToJobObject(job, process):
        raise _win_error("AssignProcessToJobObject")


def _win_query_peak(kernel32, job, info_type) -> int:
    info = info_type()
    if not kernel32.QueryInformationJobObject(job, 9, ctypes.byref(info), ctypes.sizeof(info), None):
        raise _win_error("QueryInformationJobObject")
    return int(info.PeakProcessMemoryUsed)


def run_windows(
    command: list[str], *, cwd: Path, env: dict[str, str], stdin_path: Path | None,
    stdout_path: Path, stderr_path: Path, timeout_seconds: float,
) -> ProcessSample:
    """Launch one Windows child suspended in a Job Object and measure its peak commit."""
    if os.name != "nt":
        raise OSError("Windows Job Object process adapter is unavailable on this host")
    if not command or timeout_seconds <= 0:
        raise ValueError("command and positive timeout are required")
    stdout_path.parent.mkdir(parents=True, exist_ok=True)
    stderr_path.parent.mkdir(parents=True, exist_ok=True)
    kernel32 = _windows_kernel32()
    (SECURITY_ATTRIBUTES, STARTUPINFOEX, PROCESS_INFORMATION,
     JOBOBJECT_EXTENDED_LIMIT_INFORMATION) = _windows_types()
    HANDLE = wintypes.HANDLE
    _set_signature(kernel32.CreateFileW, HANDLE,
                   [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, ctypes.POINTER(SECURITY_ATTRIBUTES),
                    wintypes.DWORD, wintypes.DWORD, HANDLE])
    _set_signature(kernel32.CreateJobObjectW, HANDLE, [wintypes.LPVOID, wintypes.LPCWSTR])
    _set_signature(kernel32.SetInformationJobObject, wintypes.BOOL,
                   [HANDLE, ctypes.c_int, wintypes.LPVOID, wintypes.DWORD])
    _set_signature(kernel32.QueryInformationJobObject, wintypes.BOOL,
                   [HANDLE, ctypes.c_int, wintypes.LPVOID, wintypes.DWORD, ctypes.POINTER(wintypes.DWORD)])
    _set_signature(kernel32.AssignProcessToJobObject, wintypes.BOOL, [HANDLE, HANDLE])
    _set_signature(kernel32.ResumeThread, wintypes.DWORD, [HANDLE])
    _set_signature(kernel32.WaitForSingleObject, wintypes.DWORD, [HANDLE, wintypes.DWORD])
    _set_signature(kernel32.TerminateJobObject, wintypes.BOOL, [HANDLE, wintypes.UINT])
    _set_signature(kernel32.TerminateProcess, wintypes.BOOL, [HANDLE, wintypes.UINT])
    _set_signature(kernel32.GetExitCodeProcess, wintypes.BOOL, [HANDLE, ctypes.POINTER(wintypes.DWORD)])
    _set_signature(kernel32.CloseHandle, wintypes.BOOL, [HANDLE])
    _set_signature(kernel32.InitializeProcThreadAttributeList, wintypes.BOOL,
                   [wintypes.LPVOID, wintypes.DWORD, wintypes.DWORD, ctypes.POINTER(ctypes.c_size_t)])
    _set_signature(kernel32.UpdateProcThreadAttribute, wintypes.BOOL,
                   [wintypes.LPVOID, wintypes.DWORD, ctypes.c_size_t, wintypes.LPVOID,
                    ctypes.c_size_t, wintypes.LPVOID, ctypes.POINTER(ctypes.c_size_t)])
    _set_signature(kernel32.DeleteProcThreadAttributeList, None, [wintypes.LPVOID])
    _set_signature(kernel32.CreateProcessW, wintypes.BOOL,
                   [wintypes.LPCWSTR, wintypes.LPWSTR, wintypes.LPVOID, wintypes.LPVOID,
                    wintypes.BOOL, wintypes.DWORD, wintypes.LPVOID, wintypes.LPCWSTR,
                    ctypes.POINTER(STARTUPINFOEX), ctypes.POINTER(PROCESS_INFORMATION)])

    GENERIC_READ, GENERIC_WRITE = 0x80000000, 0x40000000
    FILE_SHARE_READ, FILE_SHARE_WRITE = 1, 2
    CREATE_ALWAYS, OPEN_EXISTING, OPEN_ALWAYS = 2, 3, 4
    FILE_ATTRIBUTE_NORMAL, FILE_FLAG_OVERLAPPED = 0x80, 0
    INVALID_HANDLE_VALUE = ctypes.c_void_p(-1).value
    handles: list[int] = []
    attr_list = None
    attr_initialized = False
    process_info = PROCESS_INFORMATION()
    job = None
    timed_out = False
    error = None
    exit_status = None
    raw_peak = None
    started = time.perf_counter_ns()

    def open_file(path: str, access: int, disposition: int) -> int:
        security = SECURITY_ATTRIBUTES(ctypes.sizeof(SECURITY_ATTRIBUTES), None, True)
        handle = kernel32.CreateFileW(path, access, FILE_SHARE_READ | FILE_SHARE_WRITE,
                                      ctypes.byref(security), disposition, FILE_ATTRIBUTE_NORMAL, None)
        value = ctypes.cast(handle, ctypes.c_void_p).value
        if value == INVALID_HANDLE_VALUE or value is None:
            raise _win_error(f"CreateFileW({path})")
        handles.append(value)
        return value

    try:
        hin = open_file(str(stdin_path) if stdin_path else "NUL", GENERIC_READ,
                        OPEN_EXISTING)
        hout = open_file(str(stdout_path), GENERIC_WRITE, CREATE_ALWAYS)
        herr = open_file(str(stderr_path), GENERIC_WRITE, CREATE_ALWAYS)

        needed = ctypes.c_size_t()
        kernel32.InitializeProcThreadAttributeList(None, 1, 0, ctypes.byref(needed))
        attr_list = ctypes.create_string_buffer(needed.value)
        if not kernel32.InitializeProcThreadAttributeList(attr_list, 1, 0, ctypes.byref(needed)):
            raise _win_error("InitializeProcThreadAttributeList")
        attr_initialized = True
        inherited = (HANDLE * 3)(hin, hout, herr)
        if not kernel32.UpdateProcThreadAttribute(attr_list, 0, 0x00020002, inherited,
                                                  ctypes.sizeof(inherited), None, None):
            raise _win_error("UpdateProcThreadAttribute(handle list)")
        startup = STARTUPINFOEX()
        startup.StartupInfo.cb = ctypes.sizeof(STARTUPINFOEX)
        startup.StartupInfo.dwFlags = 0x100  # STARTF_USESTDHANDLES
        startup.StartupInfo.hStdInput, startup.StartupInfo.hStdOutput, startup.StartupInfo.hStdError = hin, hout, herr
        startup.lpAttributeList = ctypes.cast(attr_list, wintypes.LPVOID)
        job = kernel32.CreateJobObjectW(None, None)
        if not job:
            raise _win_error("CreateJobObjectW")
        limits = JOBOBJECT_EXTENDED_LIMIT_INFORMATION()
        limits.BasicLimitInformation.LimitFlags = 0x2000  # JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
        if not kernel32.SetInformationJobObject(job, 9, ctypes.byref(limits), ctypes.sizeof(limits)):
            raise _win_error("SetInformationJobObject")
        # list2cmdline implements the documented Windows CRT argv quoting rules.
        command_line = ctypes.create_unicode_buffer(subprocess.list2cmdline(command))
        environment = "\0".join(f"{key}={value}" for key, value in sorted(env.items())) + "\0\0"
        env_buffer = ctypes.create_unicode_buffer(environment)
        if not kernel32.CreateProcessW(None, command_line, None, None, True, 0x00080000 | 0x00000404,
                                      env_buffer, str(cwd), ctypes.byref(startup), ctypes.byref(process_info)):
            raise _win_error("CreateProcessW")
        _win_assign_process_to_job(kernel32, job, process_info.hProcess)
        for handle in handles:
            kernel32.CloseHandle(handle)
        handles.clear()
        if kernel32.ResumeThread(process_info.hThread) == 0xFFFFFFFF:
            raise _win_error("ResumeThread")
        timeout_ms = min(0xFFFFFFFE, max(1, int(timeout_seconds * 1000)))
        wait_result = kernel32.WaitForSingleObject(process_info.hProcess, timeout_ms)
        if wait_result == 0x00000102:
            timed_out = True
            if not kernel32.TerminateJobObject(job, 124):
                raise _win_error("TerminateJobObject")
            wait_result = kernel32.WaitForSingleObject(process_info.hProcess, 0xFFFFFFFF)
        if wait_result != 0:
            raise _win_error("WaitForSingleObject")
        code = wintypes.DWORD()
        if not kernel32.GetExitCodeProcess(process_info.hProcess, ctypes.byref(code)):
            raise _win_error("GetExitCodeProcess")
        exit_status = int(code.value)
        try:
            raw_peak = _win_query_peak(kernel32, job, JOBOBJECT_EXTENDED_LIMIT_INFORMATION)
        except OSError as exc:
            error = str(exc)
    except OSError as exc:
        error = str(exc)
        if process_info.hProcess:
            if job:
                kernel32.TerminateJobObject(job, 127)
            kernel32.TerminateProcess(process_info.hProcess, 127)
            kernel32.WaitForSingleObject(process_info.hProcess, 0xFFFFFFFF)
    finally:
        if attr_initialized:
            kernel32.DeleteProcThreadAttributeList(attr_list)
        for handle in handles:
            kernel32.CloseHandle(handle)
        for handle in (process_info.hThread, process_info.hProcess, job):
            if handle:
                kernel32.CloseHandle(handle)
    duration = time.perf_counter_ns() - started
    status = "timeout" if timed_out else ("completed" if exit_status is not None else "launch_error")
    peak = raw_peak if raw_peak and error is None else None
    return ProcessSample(duration, exit_status, status, peak,
                         "peak_committed_process_bytes" if peak is not None else None,
                         raw_peak, "Job Object PeakProcessMemoryUsed bytes" if peak is not None else None,
                         stdout_path, stderr_path, error)
