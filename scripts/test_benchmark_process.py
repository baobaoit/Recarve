"""Lifecycle tests for the POSIX benchmark child adapter."""

import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest import mock

import benchmark_process


@unittest.skipIf(os.name == "nt", "POSIX wait4 adapter only")
class PosixProcessTests(unittest.TestCase):
    def test_success_and_file_backed_streams(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            input_path = root / "input with spaces.txt"
            input_path.write_text("hello", encoding="utf-8")
            sample = benchmark_process.run_posix(
                [sys.executable, "-c", "import sys; data=sys.stdin.read(); print(data.upper()); print('err', file=sys.stderr)"],
                cwd=root, env=os.environ.copy(), stdin_path=input_path,
                stdout_path=root / "out.txt", stderr_path=root / "err.txt", timeout_seconds=5,
            )
            self.assertEqual("completed", sample.status)
            self.assertEqual(0, sample.exit_status)
            self.assertEqual("HELLO\n", sample.stdout_path.read_text())
            self.assertEqual("err\n", sample.stderr_path.read_text())
            self.assertGreater(sample.duration_ns, 0)
            self.assertGreater(sample.peak_memory_bytes or 0, 0)
            self.assertEqual("peak_resident_bytes", sample.memory_metric)

    def test_nonzero_exit_is_preserved(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            sample = benchmark_process.run_posix(
                [sys.executable, "-c", "raise SystemExit(7)"], cwd=root,
                env=os.environ.copy(), stdin_path=None, stdout_path=root / "o",
                stderr_path=root / "e", timeout_seconds=5,
            )
            self.assertEqual("completed", sample.status)
            self.assertEqual(7, sample.exit_status)

    def test_timeout_kills_process_group_and_reaps_child(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            sample = benchmark_process.run_posix(
                [sys.executable, "-c", "import time; time.sleep(30)"], cwd=root,
                env=os.environ.copy(), stdin_path=None, stdout_path=root / "o",
                stderr_path=root / "e", timeout_seconds=0.1,
            )
            self.assertEqual("timeout", sample.status)
            self.assertIsNotNone(sample.exit_status)
            self.assertLess(sample.duration_ns, 5_000_000_000)


@unittest.skipUnless(os.name == "nt", "Windows Job Object adapter only")
class WindowsProcessTests(unittest.TestCase):
    def run_child(self, root: Path, code: str, timeout: float = 5):
        return benchmark_process.run_windows(
            [sys.executable, "-c", code], cwd=root, env=os.environ.copy(), stdin_path=None,
            stdout_path=root / "stdout with spaces.txt", stderr_path=root / "stderr with spaces.txt",
            timeout_seconds=timeout,
        )

    def test_quoted_arguments_and_file_backed_output(self) -> None:
        with tempfile.TemporaryDirectory(prefix="benchmark path ") as temp:
            root = Path(temp)
            sample = benchmark_process.run_windows(
                [sys.executable, "-c", "import sys; print(sys.argv[1])", "argument with spaces"],
                cwd=root, env=os.environ.copy(), stdin_path=None,
                stdout_path=root / "stdout with spaces.txt", stderr_path=root / "stderr with spaces.txt",
                timeout_seconds=5,
            )
            self.assertEqual("completed", sample.status)
            self.assertEqual(0, sample.exit_status)
            self.assertEqual("argument with spaces\n", sample.stdout_path.read_text())
            self.assertEqual("peak_committed_process_bytes", sample.memory_metric)
            self.assertGreater(sample.peak_memory_bytes or 0, 0)

    def test_short_lived_child_peak_is_queried_after_exit(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            sample = self.run_child(Path(temp), "x = bytearray(24 * 1024 * 1024); x[::4096] = b'x' * len(x[::4096])")
            self.assertEqual(0, sample.exit_status)
            self.assertGreaterEqual(sample.peak_memory_bytes or 0, 24 * 1024 * 1024)

    def test_timeout_terminates_job_and_reaps_child(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            sample = self.run_child(Path(temp), "import time; time.sleep(30)", 0.1)
            self.assertEqual("timeout", sample.status)
            self.assertIsNotNone(sample.exit_status)

    def test_assignment_failure_is_retained_as_invalid_sample(self) -> None:
        with tempfile.TemporaryDirectory() as temp, mock.patch.object(
                benchmark_process, "_win_assign_process_to_job", side_effect=OSError("assignment denied")):
            sample = self.run_child(Path(temp), "pass")
            self.assertEqual("launch_error", sample.status)
            self.assertIsNone(sample.peak_memory_bytes)
            self.assertIn("assignment denied", sample.error or "")

    def test_query_failure_is_retained_as_invalid_metric(self) -> None:
        with tempfile.TemporaryDirectory() as temp, mock.patch.object(
                benchmark_process, "_win_query_peak", side_effect=OSError("query failed")):
            sample = self.run_child(Path(temp), "pass")
            self.assertEqual("completed", sample.status)
            self.assertIsNone(sample.peak_memory_bytes)
            self.assertIn("query failed", sample.error or "")


if __name__ == "__main__":
    unittest.main()
