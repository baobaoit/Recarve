"""Tests for jq compatibility report validation and partial collection."""

import argparse
import contextlib
import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest import mock

import jq_compat


class SummarizeTests(unittest.TestCase):
    def write_report(self, directory: Path, runner: str) -> None:
        directory.mkdir(parents=True, exist_ok=True)
        results = {}
        expected_exits = {"compile-error": 3, "exit-status": 7}
        for name in (*jq_compat.SUITES, *jq_compat.CASES):
            results[name] = {
                "status": "completed",
                "exit": expected_exits.get(name, 0),
                "seconds": 0.01,
            }
        report = {
            "runner": runner,
            "binary_sha256": jq_compat.JQ_SHA256,
            "suite_commit": jq_compat.SOURCE_COMMIT,
            "results": results,
        }
        (directory / "results.json").write_text(json.dumps(report), encoding="utf-8")
        for name in jq_compat.CASES:
            (directory / f"{name}.stdout").write_bytes(b"")
            (directory / f"{name}.stderr").write_bytes(b"")

    def summarize(self, report: Path, baseline: Path | None) -> tuple[int, str]:
        output = io.StringIO()
        args = argparse.Namespace(report=report, baseline=baseline)
        with contextlib.redirect_stdout(output):
            code = jq_compat.summarize(args)
        return code, output.getvalue()

    def setUp(self) -> None:
        self.temporary_directory = tempfile.TemporaryDirectory()
        self.root = Path(self.temporary_directory.name)
        self.baseline = self.root / "baseline"
        self.target = self.root / "target"
        self.write_report(self.baseline, "Darwin arm64")
        self.write_report(self.target, "Linux x86_64")

    def test_windows_path_to_msys(self) -> None:
        self.assertEqual(
            jq_compat.windows_path_to_msys(r"D:\a\Recarve\tests\data.json"),
            "/d/a/Recarve/tests/data.json",
        )
        with self.assertRaises(ValueError):
            jq_compat.windows_path_to_msys("relative/data.json")

    def test_positive_instruction_limit(self) -> None:
        self.assertEqual(jq_compat.positive_instruction_limit("3000000000"), 3_000_000_000)
        for value in ("0", "-1", "not-a-number"):
            with self.subTest(value=value), self.assertRaises(argparse.ArgumentTypeError):
                jq_compat.positive_instruction_limit(value)

    def tearDown(self) -> None:
        self.temporary_directory.cleanup()

    def test_valid_reports(self) -> None:
        code, output = self.summarize(self.target, self.baseline)
        self.assertEqual(code, 0)
        self.assertIn("24 matched or passed, 0 failed", output)

    def test_missing_or_invalid_report(self) -> None:
        missing = self.root / "missing"
        code, output = self.summarize(missing, self.baseline)
        self.assertEqual(code, 1)
        self.assertIn("target report", output)
        self.assertIn("results.json", output)

        (self.target / "results.json").write_text("{bad json", encoding="utf-8")
        code, output = self.summarize(self.target, self.baseline)
        self.assertEqual(code, 1)
        self.assertIn("invalid", output)

        (self.target / "results.json").write_text("[]", encoding="utf-8")
        code, output = self.summarize(self.target, self.baseline)
        self.assertEqual(code, 1)
        self.assertIn("object", output)

        (self.baseline / "results.json").write_text("{bad json", encoding="utf-8")
        code, output = self.summarize(self.target, self.baseline)
        self.assertEqual(code, 1)
        self.assertIn("native report", output)

    def test_wrong_provenance(self) -> None:
        for field in ("binary_sha256", "suite_commit"):
            with self.subTest(field=field):
                for report_dir in (self.baseline, self.target):
                    report_path = report_dir / "results.json"
                    report = json.loads(report_path.read_text(encoding="utf-8"))
                    report[field] = "wrong-but-equal"
                    report_path.write_text(json.dumps(report), encoding="utf-8")
                code, output = self.summarize(self.target, self.baseline)
                self.assertEqual(code, 1)
                self.assertIn("pinned", output)
                self.write_report(self.baseline, "Darwin arm64")
                self.write_report(self.target, "Linux x86_64")

        native_path = self.baseline / "results.json"
        native = json.loads(native_path.read_text(encoding="utf-8"))
        native["runner"] = "Linux x86_64"
        native_path.write_text(json.dumps(native), encoding="utf-8")
        code, output = self.summarize(self.target, self.baseline)
        self.assertEqual(code, 1)
        self.assertIn("Darwin arm64", output)

        code, output = self.summarize(self.baseline, None)
        self.assertEqual(code, 1)
        self.assertIn("Darwin arm64", output)

    def test_missing_or_invalid_case(self) -> None:
        target_path = self.target / "results.json"
        target = json.loads(target_path.read_text(encoding="utf-8"))
        del target["results"]["version"]
        target_path.write_text(json.dumps(target), encoding="utf-8")
        code, output = self.summarize(self.target, self.baseline)
        self.assertEqual(code, 1)
        self.assertIn("version", output)
        self.assertIn("missing", output)

        target["results"]["version"] = {"status": "completed", "exit": True, "seconds": 0.1}
        target_path.write_text(json.dumps(target), encoding="utf-8")
        code, output = self.summarize(self.target, self.baseline)
        self.assertEqual(code, 1)
        self.assertIn("version", output)
        self.assertIn("invalid", output)

        target["results"]["version"] = {"status": "completed", "exit": 0, "seconds": float("nan")}
        target_path.write_text(json.dumps(target), encoding="utf-8")
        code, output = self.summarize(self.target, self.baseline)
        self.assertEqual(code, 1)
        self.assertIn("duration", output)

    def test_missing_stream(self) -> None:
        (self.target / "version.stdout").unlink()
        code, output = self.summarize(self.target, self.baseline)
        self.assertEqual(code, 1)
        self.assertIn("version", output)
        self.assertIn("stdout", output)

        (self.target / "version.stdout").write_bytes(b"")
        (self.baseline / "version.stderr").unlink()
        code, output = self.summarize(self.target, self.baseline)
        self.assertEqual(code, 1)
        self.assertIn("version", output)
        self.assertIn("stderr", output)

    def test_timeout_and_mismatch(self) -> None:
        target_path = self.target / "results.json"
        target = json.loads(target_path.read_text(encoding="utf-8"))
        target["results"]["jqtest"].update(status="timed out", exit=None)
        target["results"]["version"]["exit"] = 2
        target_path.write_text(json.dumps(target), encoding="utf-8")
        (self.target / "json-add.stdout").write_bytes(b"different\r\n")
        code, output = self.summarize(self.target, self.baseline)
        self.assertEqual(code, 1)
        self.assertIn("timed out", output)
        self.assertIn("version", output)
        self.assertIn("json-add", output)
        self.assertIn("stdout", output)

    def test_collect_preserves_partial_results(self) -> None:
        source = self.root / "jq-source"
        source.mkdir()
        binary = self.root / "jq-macos-arm64"
        binary.write_bytes(b"fake executable for mocked checksum")
        report = self.root / "partial"
        args = argparse.Namespace(
            source=source,
            binary=binary,
            recarve=None,
            report=report,
            suite_timeout=180,
        )
        first_result = {"status": "completed", "exit": 0, "seconds": 0.01}
        with (
            mock.patch.object(
                jq_compat.hashlib,
                "sha256",
                return_value=mock.Mock(hexdigest=lambda: jq_compat.JQ_SHA256),
            ),
            mock.patch.object(
                jq_compat.subprocess,
                "check_output",
                return_value=jq_compat.SOURCE_COMMIT,
            ),
            mock.patch.object(
                jq_compat,
                "run",
                side_effect=[first_result, OSError("simulated launch failure")],
            ),
        ):
            with self.assertRaisesRegex(OSError, "simulated launch failure"):
                jq_compat.collect(args)

        partial = json.loads((report / "results.json").read_text(encoding="utf-8"))
        self.assertEqual(partial["results"], {jq_compat.SUITES[0]: first_result})
        code, output = self.summarize(report, self.baseline)
        self.assertEqual(code, 1)
        self.assertIn(jq_compat.SUITES[1], output)

        stale_report = self.root / "stale"
        stale_report.mkdir()
        (stale_report / "results.json").write_text('{"stale": true}', encoding="utf-8")
        invalid_args = argparse.Namespace(
            source=source,
            binary=binary,
            recarve=None,
            report=stale_report,
            suite_timeout=180,
        )
        with (
            mock.patch.object(
                jq_compat.hashlib,
                "sha256",
                return_value=mock.Mock(hexdigest=lambda: "wrong checksum"),
            ),
            self.assertRaisesRegex(SystemExit, "Unexpected jq Mach-O SHA-256"),
        ):
            jq_compat.collect(invalid_args)
        self.assertFalse((stale_report / "results.json").exists())

    def test_collect_scopes_long_limit_to_three_suites(self) -> None:
        source = self.root / "jq-source"
        source.mkdir()
        binary = self.root / "jq-macos-arm64"
        binary.write_bytes(b"fake executable for mocked checksum")
        report = self.root / "scoped-limit"
        args = argparse.Namespace(
            source=source,
            binary=binary,
            recarve=self.root / "recarve",
            report=report,
            suite_timeout=180,
            long_suite_instruction_limit=3_000_000_000,
        )
        native_args = argparse.Namespace(
            source=source,
            binary=binary,
            recarve=None,
            report=self.root / "native-with-long-limit",
            suite_timeout=180,
            long_suite_instruction_limit=3_000_000_000,
        )
        with self.assertRaisesRegex(SystemExit, "requires --recarve"):
            jq_compat.collect(native_args)

        calls = []

        def fake_run(command, cwd, env, stdin, report, name, timeout):
            calls.append((name, dict(env), timeout))
            return {"status": "completed", "exit": 0, "seconds": 0.01}

        with (
            mock.patch.dict(jq_compat.os.environ, {"RECARVE_INSTRUCTION_LIMIT": "200000000"}, clear=True),
            mock.patch.object(
                jq_compat.hashlib,
                "sha256",
                return_value=mock.Mock(hexdigest=lambda: jq_compat.JQ_SHA256),
            ),
            mock.patch.object(
                jq_compat.subprocess,
                "check_output",
                return_value=jq_compat.SOURCE_COMMIT,
            ),
            mock.patch.object(jq_compat, "run", side_effect=fake_run),
        ):
            jq_compat.collect(args)

        limits = {name: env["RECARVE_INSTRUCTION_LIMIT"] for name, env, _ in calls}
        for name in jq_compat.LONG_INSTRUCTION_SUITES:
            self.assertEqual(limits[name], "3000000000")
        for name in set(jq_compat.SUITES) - jq_compat.LONG_INSTRUCTION_SUITES:
            self.assertEqual(limits[name], "200000000")
        for name in jq_compat.CASES:
            self.assertEqual(limits[name], "200000000")
        self.assertTrue(all(timeout == 180 for _, _, timeout in calls[: len(jq_compat.SUITES)]))


if __name__ == "__main__":
    unittest.main()
