"""Lifecycle tests for the POSIX benchmark child adapter."""

import os
from pathlib import Path
import sys
import tempfile
import unittest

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


if __name__ == "__main__":
    unittest.main()
