"""Fresh-process timing and peak-memory adapters for jq benchmarks."""

from __future__ import annotations

from dataclasses import dataclass
import os
from pathlib import Path
import signal
import subprocess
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


def run_windows(*args, **kwargs) -> ProcessSample:
    """Windows Job Object adapter, implemented in the Windows-specific task."""
    raise OSError("Windows Job Object adapter is not implemented")
