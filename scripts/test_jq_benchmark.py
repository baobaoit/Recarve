"""Focused contract tests for jq benchmark manifests."""

import copy
import hashlib
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from argparse import Namespace
from unittest import mock

import jq_benchmark


ROOT = Path(__file__).resolve().parents[1]
DRAFT = ROOT / "benchmarks/jq/draft.json"


class ManifestTests(unittest.TestCase):
    def setUp(self) -> None:
        self.manifest = json.loads(DRAFT.read_text(encoding="utf-8"))

    def test_draft_has_required_coverage(self) -> None:
        self.assertEqual([], jq_benchmark.validate_manifest(self.manifest))

    def test_sample_policy_rejects_repeated_execution_order(self) -> None:
        policy = copy.deepcopy(self.manifest["sample_policy"])
        self.assertEqual(6, len(jq_benchmark.execution_orders(policy)))
        policy["execution_orders"][-1] = policy["execution_orders"][0]
        with self.assertRaisesRegex(ValueError, "six distinct"):
            jq_benchmark.execution_orders(policy)

    def test_adapter_os_error_is_returned_as_failed_sample(self) -> None:
        adapter = "benchmark_process.run_windows" if os.name == "nt" else "jq_benchmark.run_posix"
        with mock.patch(adapter, side_effect=OSError("cannot start measurement")):
            sample = jq_benchmark._execute(["jq"], ROOT, {}, None, ROOT / "out", ROOT / "err", 1)
        self.assertEqual("measurement_error", sample["execution_status"])
        self.assertIsNone(sample["duration_ns"])
        self.assertEqual("cannot start measurement", sample["error"])

    def test_windows_native_version_sets_binary_mode_before_early_exit(self) -> None:
        case = next(c for c in self.manifest["workload_cases"] if c["case_id"] == "startup-version")
        executable, guest, fixture = (Path(name) for name in ("jq.exe", "jq-macos-arm64", "fixture"))
        with mock.patch.object(jq_benchmark.os, "name", "nt"):
            command = jq_benchmark._command("native", executable, guest, case, fixture)
        self.assertEqual(["jq.exe", "--binary", "--version"], command)

    def test_canonical_hash_ignores_object_key_order(self) -> None:
        reordered = dict(reversed(list(self.manifest.items())))
        self.assertEqual(jq_benchmark.manifest_id(self.manifest), jq_benchmark.manifest_id(reordered))

    def test_duplicate_case_is_rejected(self) -> None:
        invalid = copy.deepcopy(self.manifest)
        invalid["workload_cases"].append(copy.deepcopy(invalid["workload_cases"][0]))
        self.assertTrue(any("case_id must be unique" in error for error in jq_benchmark.validate_manifest(invalid)))

    def test_missing_required_coverage_is_rejected(self) -> None:
        invalid = copy.deepcopy(self.manifest)
        invalid["workload_cases"] = [case for case in invalid["workload_cases"] if case["case_id"] != "regex-large"]
        self.assertTrue(any("workload coverage missing" in error for error in jq_benchmark.validate_manifest(invalid)))

    def test_frozen_manifest_requires_valid_hash_and_calibration(self) -> None:
        invalid = copy.deepcopy(self.manifest)
        invalid["state"] = "frozen"
        invalid["manifest_id"] = "0" * 64
        self.assertTrue(any("canonical manifest hash" in error for error in jq_benchmark.validate_manifest(invalid, require_frozen=True)))
        self.assertTrue(any("calibration evidence" in error for error in jq_benchmark.validate_manifest(invalid, require_frozen=True)))

    def test_input_hash_and_byte_count_are_verified(self) -> None:
        case = self.manifest["workload_cases"][0]
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            (root / case["input_path"]).write_bytes(b"tampered")
            errors = jq_benchmark.verify_input_files(self.manifest, root)
            self.assertTrue(any(case["case_id"] in error and "mismatch" in error for error in errors))

    def test_input_path_traversal_is_rejected(self) -> None:
        invalid = copy.deepcopy(self.manifest)
        invalid["workload_cases"][0]["input_path"] = "../outside.json"
        self.assertTrue(any("safe relative path" in error for error in jq_benchmark.validate_manifest(invalid)))

    def test_generator_revision_must_be_full_commit_and_startup_inventory_complete(self) -> None:
        invalid = copy.deepcopy(self.manifest)
        invalid["generator_revision"] = "not-a-revision"
        invalid["workload_cases"] = [case for case in invalid["workload_cases"] if case["case_id"] != "startup-version"]
        errors = jq_benchmark.validate_manifest(invalid)
        self.assertTrue(any("generator_revision" in error for error in errors))
        self.assertTrue(any("three startup cases" in error for error in errors))

    def test_windows_native_args_must_be_string_array(self) -> None:
        invalid = copy.deepcopy(self.manifest)
        invalid["workload_cases"][0]["native_windows_args"] = ["--binary", 4]
        self.assertTrue(any("native_windows_args" in error for error in jq_benchmark.validate_manifest(invalid)))

    def test_build_metadata_rejects_moving_or_incomplete_identity(self) -> None:
        metadata = {"source_sha": self.manifest["baseline_runtime"]["revision"], "binary_sha256": "a" * 64,
                    "lockfile_sha256": "b" * 64, "rustc_version": "rustc 1.90.0", "build_command": ["cargo"], "host": "linux"}
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "metadata.json"
            path.write_text(json.dumps(metadata))
            loaded = jq_benchmark.read_build_metadata(path)
            jq_benchmark.validate_baseline_identity(self.manifest, loaded)
            metadata["source_sha"] = "1" * 40
            path.write_text(json.dumps(metadata))
            loaded = jq_benchmark.read_build_metadata(path)
            with self.assertRaisesRegex(ValueError, "revision mismatch"):
                jq_benchmark.validate_baseline_identity(self.manifest, loaded)

    def test_candidate_identity_accepts_its_own_committed_lockfile(self) -> None:
        revision = subprocess.run(
            ["git", "rev-parse", "HEAD"], cwd=ROOT, capture_output=True, check=True,
        ).stdout.decode("ascii").strip()
        lockfile = subprocess.run(
            ["git", "show", f"{revision}:Cargo.lock"], cwd=ROOT, capture_output=True, check=True,
        ).stdout
        candidate_hash = hashlib.sha256(lockfile).hexdigest()
        metadata = {"source_sha": revision, "lockfile_sha256": candidate_hash}

        jq_benchmark.validate_candidate_identity(ROOT, revision, metadata)

        self.assertNotEqual(self.manifest["baseline_runtime"]["lockfile_sha256"], candidate_hash)

    def test_candidate_identity_rejects_revision_and_lockfile_mismatches(self) -> None:
        revision = subprocess.run(
            ["git", "rev-parse", "HEAD"], cwd=ROOT, capture_output=True, check=True,
        ).stdout.decode("ascii").strip()
        lockfile = subprocess.run(
            ["git", "show", f"{revision}:Cargo.lock"], cwd=ROOT, capture_output=True, check=True,
        ).stdout
        metadata = {"source_sha": revision, "lockfile_sha256": hashlib.sha256(lockfile).hexdigest()}

        with self.assertRaisesRegex(ValueError, "revision mismatch"):
            jq_benchmark.validate_candidate_identity(ROOT, "1" * 40, metadata)
        metadata["lockfile_sha256"] = "0" * 64
        with self.assertRaisesRegex(ValueError, "lockfile hash differs"):
            jq_benchmark.validate_candidate_identity(ROOT, revision, metadata)

    def test_candidate_identity_requires_an_available_full_commit_sha(self) -> None:
        metadata = {"source_sha": "a" * 40, "lockfile_sha256": "b" * 64}
        with self.assertRaisesRegex(ValueError, "full lowercase commit SHA"):
            jq_benchmark.validate_candidate_identity(ROOT, "abc123", metadata)
        with self.assertRaisesRegex(ValueError, "not an available commit"):
            jq_benchmark.validate_candidate_identity(ROOT, "a" * 40, metadata)

    def test_collect_parser_requires_candidate_ref(self) -> None:
        parser = jq_benchmark.build_parser()
        output = io.StringIO()
        with mock.patch("sys.stdout", output), self.assertRaises(SystemExit):
            parser.parse_args(["collect", "--help"])
        self.assertIn("--candidate-ref", output.getvalue())

    def test_executable_hash_is_checked_before_version_execution(self) -> None:
        path = Path(sys.executable)
        expected = hashlib.sha256(path.read_bytes()).hexdigest()
        probe = ["-c", "print('jq-1.8.1')"]
        identity = jq_benchmark.executable_identity(path, role="native", expected_sha256=expected,
            version_args=probe, jq_version="jq-1.8.1", asset_or_revision="pinned-test")
        self.assertEqual(expected, identity["executable_sha256"])
        with mock.patch.object(jq_benchmark.subprocess, "run") as launch:
            with self.assertRaisesRegex(ValueError, "SHA-256 mismatch"):
                jq_benchmark.executable_identity(path, role="native", expected_sha256="0" * 64,
                    version_args=probe, jq_version="jq-1.8.1", asset_or_revision="pinned-test")
            launch.assert_not_called()

    def test_host_and_comparison_environment_are_captured(self) -> None:
        host = jq_benchmark.host_identity()
        self.assertIn(host["architecture"], ("x86_64", "AMD64"))
        environment = jq_benchmark.comparison_environment(self.manifest)
        self.assertEqual("C", environment["LC_ALL"])
        self.assertEqual("UTC", environment["TZ"])

    def _freeze_reports(self, root: Path, *, hosts=None, mutate=None) -> tuple[Path, list[Path]]:
        manifest_path = root / "draft.json"
        manifest_path.write_text(json.dumps(self.manifest), encoding="utf-8")
        paths = []
        hosts = hosts or ["Linux", "Windows", "Darwin"]
        for index, host in enumerate(hosts):
            directory = root / f"{host}-{index}"
            directory.mkdir()
            path = directory / "calibration.json"
            cases = []
            refs = {}
            for case in self.manifest["workload_cases"]:
                sample = {"duration_ns": 1_000_000_000, "execution_status": "completed",
                          "exit_status": case["expected_exit_status"], "peak_memory_bytes": 1024,
                          "memory_metric": "peak_committed_process_bytes" if host == "Windows" else "peak_resident_bytes",
                          "error": None}
                row = {"case_id": case["case_id"], "correctness": "passed", "native": sample,
                       "baseline": sample, "native_runs": [copy.deepcopy(sample) for _ in range(3)]}
                cases.append(row)
                refs[case["case_id"]] = {"stdout_sha256": "a" * 64, "stderr_sha256": "b" * 64,
                                          "exit_status": case["expected_exit_status"]}
            payload = {"schema_version": 1, "kind": "calibration", "status": "passed",
                       "host": {"platform": host}, "manifest_sha256": "manifest-hash",
                       "jq_version": self.manifest["jq_version"],
                       "guest_sha256": self.manifest["asset_records"]["guest"]["sha256"],
                       "native_identity": {"executable_sha256": self.manifest["asset_records"][
                           {"Linux": "linux-native", "Windows": "windows-native", "Darwin": "intel-macos-native"}[host]]["sha256"]},
                       "baseline_metadata": {"source_sha": self.manifest["baseline_runtime"]["revision"],
                                             "lockfile_sha256": self.manifest["baseline_runtime"]["lockfile_sha256"],
                                             "rustc_version": "rustc 1.90.0 (test build)"},
                       "cases": cases, "expected_references": refs}
            if mutate:
                mutate(payload)
            path.write_text(json.dumps(payload), encoding="utf-8")
            paths.append(directory)
        return manifest_path, paths

    def _run_freeze(self, root: Path, manifest_path: Path, reports: list[Path]) -> int:
        output = root / "frozen.json"
        hashes = {str(manifest_path): "manifest-hash",
                  str(ROOT / "benchmarks/jq/generate_inputs.py"): self.manifest["generator_sha256"]}
        hashes.update({str(p / "calibration.json"): "report-hash" for p in reports})
        with mock.patch.object(jq_benchmark, "_sha", side_effect=lambda p: hashes[str(p)]), \
             mock.patch.object(jq_benchmark, "_generator_revision", return_value=self.manifest["generator_revision"]):
            return jq_benchmark.freeze(Namespace(manifest=manifest_path, calibration=reports, output=output))

    def test_freeze_writes_canonical_manifest_for_three_complete_host_reports(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            manifest_path, reports = self._freeze_reports(root)
            self.assertEqual(0, self._run_freeze(root, manifest_path, reports))
            frozen = json.loads((root / "frozen.json").read_text(encoding="utf-8"))
            self.assertEqual([], jq_benchmark.validate_manifest(frozen, require_frozen=True))
            self.assertEqual(jq_benchmark.manifest_id(frozen), frozen["manifest_id"])
            self.assertEqual({"linux", "windows", "darwin"},
                             set(frozen["workload_cases"][0]["calibration_duration_ns_by_host"]))

    def test_freeze_rejects_duplicate_case_rows_even_when_coverage_matches(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            def duplicate(payload):
                payload["cases"].append(copy.deepcopy(payload["cases"][0]))
            manifest_path, reports = self._freeze_reports(root, mutate=duplicate)
            with self.assertRaisesRegex(ValueError, "case coverage mismatch"):
                self._run_freeze(root, manifest_path, reports)

    def test_freeze_rejects_missing_or_duplicate_host_invocations(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            manifest_path, reports = self._freeze_reports(root, hosts=["Linux", "Linux"])
            with self.assertRaisesRegex(ValueError, "exactly three"):
                self._run_freeze(root, manifest_path, reports)
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            manifest_path, reports = self._freeze_reports(root, hosts=["Linux", "Linux", "Windows"])
            with self.assertRaisesRegex(ValueError, "duplicate calibration host"):
                self._run_freeze(root, manifest_path, reports)

    def test_freeze_rejects_missing_case_row(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            def remove_case(payload):
                payload["cases"].pop()
            manifest_path, reports = self._freeze_reports(root, mutate=remove_case)
            with self.assertRaisesRegex(ValueError, "case coverage mismatch"):
                self._run_freeze(root, manifest_path, reports)

    def test_freeze_rejects_failed_or_unusable_large_case_evidence(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            def bad_metrics(payload):
                row = next(c for c in payload["cases"] if c["case_id"] == "filter-large")
                row["native_runs"][1]["peak_memory_bytes"] = None
            manifest_path, reports = self._freeze_reports(root, mutate=bad_metrics)
            with self.assertRaisesRegex(ValueError, "resource metrics"):
                self._run_freeze(root, manifest_path, reports)

    def test_freeze_recomputes_native_median_and_checks_metric_kind(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            def wrong_median(payload):
                row = next(c for c in payload["cases"] if c["case_id"] == "filter-large")
                row["native_runs"][0]["duration_ns"] = 7
                row["native_runs"][1]["duration_ns"] = 8
            manifest_path, reports = self._freeze_reports(root, mutate=wrong_median)
            with self.assertRaisesRegex(ValueError, "median does not match"):
                self._run_freeze(root, manifest_path, reports)
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            def wrong_metric(payload):
                row = next(c for c in payload["cases"] if c["case_id"] == "filter-large")
                row["native_runs"][0]["memory_metric"] = "some metric"
            manifest_path, reports = self._freeze_reports(root, mutate=wrong_metric)
            with self.assertRaisesRegex(ValueError, "resource metrics"):
                self._run_freeze(root, manifest_path, reports)

    def test_freeze_checks_generator_revision_identity(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            manifest_path, reports = self._freeze_reports(root)
            with mock.patch.object(jq_benchmark, "_sha", return_value=self.manifest["generator_sha256"]), \
                 mock.patch.object(jq_benchmark, "_generator_revision", return_value="f" * 40):
                with self.assertRaisesRegex(ValueError, "generator revision"):
                    jq_benchmark.freeze(Namespace(manifest=manifest_path, calibration=reports, output=root / "frozen.json"))

    def test_freeze_rejects_failed_runs_even_if_report_claims_passed(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            def failed(payload):
                payload["cases"][0]["baseline"]["execution_status"] = "timeout"
            manifest_path, reports = self._freeze_reports(root, mutate=failed)
            with self.assertRaisesRegex(ValueError, "failed execution evidence"):
                self._run_freeze(root, manifest_path, reports)


if __name__ == "__main__":
    unittest.main()
