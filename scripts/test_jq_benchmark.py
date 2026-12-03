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
import jq_benchmark_stats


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
                    "lockfile_sha256": self.manifest["baseline_runtime"]["lockfile_sha256"],
                    "rustc_version": "rustc 1.90.0", "build_command": ["cargo"], "host": "linux",
                    "unicorn_source": self.manifest["baseline_runtime"]["unicorn_source"]}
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
        vendor_tree_oid = subprocess.run(
            ["git", "rev-parse", f"{revision}:{jq_benchmark.UNICORN_VENDOR_PATH}"],
            cwd=ROOT, capture_output=True, check=True,
        ).stdout.decode("ascii").strip()
        metadata = {"source_sha": revision, "lockfile_sha256": candidate_hash,
                    "unicorn_source": {"kind": "vendored", "version": "2.1.5",
                                       "vendor_path": jq_benchmark.UNICORN_VENDOR_PATH,
                                       "vendor_tree_oid": vendor_tree_oid}}

        jq_benchmark.validate_candidate_identity(ROOT, revision, metadata)

        self.assertNotEqual(self.manifest["baseline_runtime"]["lockfile_sha256"], candidate_hash)

    def test_candidate_identity_rejects_revision_and_lockfile_mismatches(self) -> None:
        revision = subprocess.run(
            ["git", "rev-parse", "HEAD"], cwd=ROOT, capture_output=True, check=True,
        ).stdout.decode("ascii").strip()
        lockfile = subprocess.run(
            ["git", "show", f"{revision}:Cargo.lock"], cwd=ROOT, capture_output=True, check=True,
        ).stdout
        vendor_tree_oid = subprocess.run(
            ["git", "rev-parse", f"{revision}:{jq_benchmark.UNICORN_VENDOR_PATH}"],
            cwd=ROOT, capture_output=True, check=True,
        ).stdout.decode("ascii").strip()
        metadata = {"source_sha": revision, "lockfile_sha256": hashlib.sha256(lockfile).hexdigest(),
                    "unicorn_source": {"kind": "vendored", "version": "2.1.5",
                                       "vendor_path": jq_benchmark.UNICORN_VENDOR_PATH,
                                       "vendor_tree_oid": vendor_tree_oid}}

        with self.assertRaisesRegex(ValueError, "revision mismatch"):
            jq_benchmark.validate_candidate_identity(ROOT, "1" * 40, metadata)
        metadata["lockfile_sha256"] = "0" * 64
        with self.assertRaisesRegex(ValueError, "lockfile hash differs"):
            jq_benchmark.validate_candidate_identity(ROOT, revision, metadata)

    def test_unicorn_source_identity_uses_cargo_resolution_and_lockfile(self) -> None:
        registry_source = "registry+https://github.com/rust-lang/crates.io-index"
        registry_checksum = "a" * 64
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            (root / "Cargo.lock").write_text(
                f'[[package]]\nname = "unicorn-engine-sys"\nversion = "2.1.5"\n'
                f'source = "{registry_source}"\nchecksum = "{registry_checksum}"\n',
                encoding="utf-8",
            )
            cargo = subprocess.CompletedProcess([], 0, json.dumps({"packages": [{
                "name": "unicorn-engine-sys", "version": "2.1.5", "source": registry_source,
                "manifest_path": str(root / "registry" / "Cargo.toml"),
            }]}), "")
            with mock.patch.object(jq_benchmark.subprocess, "run", return_value=cargo):
                identity = jq_benchmark.unicorn_source_identity(root, "a" * 40)
        self.assertEqual({"kind": "registry", "version": "2.1.5", "registry_checksum": registry_checksum}, identity)

    def test_unicorn_source_identity_records_the_vendored_tree(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            vendor_manifest = root / jq_benchmark.UNICORN_VENDOR_PATH / "Cargo.toml"
            vendor_manifest.parent.mkdir(parents=True)
            vendor_manifest.write_text("[package]\nname = 'unicorn-engine-sys'\nversion = '2.1.5'\n", encoding="utf-8")
            (root / "Cargo.lock").write_text(
                '[[package]]\nname = "unicorn-engine-sys"\nversion = "2.1.5"\n', encoding="utf-8",
            )
            cargo = subprocess.CompletedProcess([], 0, json.dumps({"packages": [{
                "name": "unicorn-engine-sys", "version": "2.1.5", "source": None,
                "manifest_path": str(vendor_manifest),
            }]}), "")
            tree = subprocess.CompletedProcess([], 0, "b" * 40, "")
            with mock.patch.object(jq_benchmark.subprocess, "run", side_effect=[cargo, tree]):
                identity = jq_benchmark.unicorn_source_identity(root, "a" * 40)
        self.assertEqual({"kind": "vendored", "version": "2.1.5",
                          "vendor_path": jq_benchmark.UNICORN_VENDOR_PATH,
                          "vendor_tree_oid": "b" * 40}, identity)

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
                                             "unicorn_source": self.manifest["baseline_runtime"]["unicorn_source"],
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


class CalibrationTests(unittest.TestCase):
    def _calibrate(self, root: Path, *, mismatch: bool = False):
        manifest = json.loads(DRAFT.read_text(encoding="utf-8"))
        manifest["workload_cases"] = [next(case for case in manifest["workload_cases"] if case["case_id"] == "filter-small")]
        generator = ROOT / "benchmarks" / "jq" / "generate_inputs.py"
        manifest["generator_sha256"] = hashlib.sha256(generator.read_bytes()).hexdigest()
        manifest["generator_revision"] = jq_benchmark._generator_revision(generator)
        manifest_path = root / "draft.json"
        manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
        inputs = root / "inputs"
        inputs.mkdir()
        native, guest = root / "jq", root / "guest"
        native.write_bytes(b"native executable")
        guest.write_bytes(b"guest executable")
        manifest["asset_records"]["guest"]["sha256"] = hashlib.sha256(guest.read_bytes()).hexdigest()
        manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
        baseline = root / "baseline" / "recarve"
        baseline.parent.mkdir()
        baseline.write_bytes(b"baseline executable")
        metadata = {"source_sha": manifest["baseline_runtime"]["revision"],
                    "binary_sha256": hashlib.sha256(baseline.read_bytes()).hexdigest(),
                    "lockfile_sha256": manifest["baseline_runtime"]["lockfile_sha256"],
                    "unicorn_source": manifest["baseline_runtime"]["unicorn_source"],
                    "rustc_version": "rustc 1.90.0 (test)", "build_command": ["cargo", "build", "--release", "--locked"],
                    "host": "linux-x86_64"}
        (baseline.parent / "metadata.json").write_text(json.dumps(metadata), encoding="utf-8")
        host = {"platform": "Linux", "architecture": "x86_64", "runner_label": "fixture"}
        args = Namespace(manifest=manifest_path, inputs=inputs, native=native, baseline=baseline,
                         guest=guest, report=root / "calibration")
        outputs = []
        native_durations = iter((100, 300, 200))

        def execute(command, cwd, env, input_file, stdout_path, stderr_path, timeout):
            role = "native" if Path(command[0]) == native.resolve() else "baseline"
            stdout = b"native output\n" if role == "native" or not mismatch else b"baseline output differs\n"
            stderr = b""
            stdout_path.parent.mkdir(parents=True, exist_ok=True)
            stdout_path.write_bytes(stdout)
            stderr_path.write_bytes(stderr)
            outputs.append((role, stdout_path, stderr_path))
            duration = next(native_durations) if role == "native" else 500
            return {"duration_ns": duration, "exit_status": 0, "execution_status": "completed",
                    "peak_memory_bytes": 4096, "memory_metric": "peak_resident_bytes",
                    "raw_memory_value": 4, "conversion_rule": "fixture", "error": None}

        native_identity = {"role": "native", "executable_sha256": "a" * 64,
                           "asset_revision_identifier": manifest["jq_source_commit"], "version_output": "jq-1.8.1"}
        with (mock.patch.object(jq_benchmark, "_load_manifest", return_value=manifest),
              mock.patch.object(jq_benchmark, "verify_input_files", return_value=[]),
              mock.patch.object(jq_benchmark, "host_identity", return_value=host),
              mock.patch.object(jq_benchmark, "read_build_metadata", return_value=metadata),
              mock.patch.object(jq_benchmark, "executable_identity", return_value=native_identity),
              mock.patch.object(jq_benchmark, "_execute", side_effect=execute)):
            status = jq_benchmark.calibrate(args)
        report = json.loads((args.report / "calibration.json").read_text(encoding="utf-8"))
        return status, report, outputs

    def test_calibration_projects_both_emulated_roles_for_two_batches(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            status, report, _ = self._calibrate(Path(temp))
        self.assertEqual(0, status)
        self.assertEqual("passed", report["status"])
        self.assertEqual(3, len(report["cases"][0]["native_runs"]))
        self.assertEqual(200, report["cases"][0]["native"]["duration_ns"])
        self.assertEqual(500, report["cases"][0]["baseline"]["duration_ns"])
        self.assertAlmostEqual((200 + 2 * 500) * 14 * 2 / 1_000_000_000,
                               report["projected_full_acceptance_seconds_per_host"])

    def test_calibration_retains_baseline_output_failure_and_case_category(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            status, report, outputs = self._calibrate(Path(temp), mismatch=True)
            case = report["cases"][0]
            self.assertEqual(b"baseline output differs\n", (Path(temp) / "calibration" / case["baseline_stdout"]).read_bytes())
        self.assertEqual(1, status)
        self.assertEqual("failed", report["status"])
        self.assertEqual("filter", case["category"])
        self.assertEqual("failed", case["correctness"])
        self.assertEqual(500, case["baseline"]["duration_ns"])
        self.assertIsNone(report["projected_full_acceptance_seconds_per_host"])
        self.assertTrue(any(role == "baseline" for role, _, _ in outputs))


class CollectorTests(unittest.TestCase):
    def _collect(self, root: Path, mismatch: str | None = None, interrupt_after: int | None = None,
                 case_id: str = "filter-small"):
        manifest = json.loads(DRAFT.read_text(encoding="utf-8"))
        manifest["manifest_id"] = "a" * 64
        generator = ROOT / "benchmarks" / "jq" / "generate_inputs.py"
        manifest["generator_sha256"] = hashlib.sha256(generator.read_bytes()).hexdigest()
        case = next(item for item in manifest["workload_cases"] if item["case_id"] == case_id)
        manifest["workload_cases"] = [case]
        expected_stdout, expected_stderr = b"portable jq output\n", b""
        case["reference_kind"] = "portable"
        case["reference_hashes"] = {
            "stdout_sha256": hashlib.sha256(expected_stdout).hexdigest(),
            "stderr_sha256": hashlib.sha256(expected_stderr).hexdigest(),
        }
        manifest_path = root / "manifest.json"
        inputs = root / "inputs"
        inputs.mkdir(exist_ok=True)
        guest = root / "jq-macos-arm64"
        guest.write_bytes(b"pinned guest fixture")
        manifest["asset_records"]["guest"]["sha256"] = hashlib.sha256(guest.read_bytes()).hexdigest()
        manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
        native = root / "jq"
        native.write_bytes(b"native fixture")
        baseline = root / "baseline" / "recarve.exe"
        candidate = root / "candidate" / "recarve.exe"
        baseline.parent.mkdir(exist_ok=True)
        candidate.parent.mkdir(exist_ok=True)
        baseline.write_bytes(b"baseline fixture")
        candidate.write_bytes(b"candidate fixture")
        candidate_ref = subprocess.run(
            ["git", "rev-parse", "HEAD"], cwd=ROOT, capture_output=True, check=True,
        ).stdout.decode("ascii").strip()
        candidate_lock = subprocess.run(
            ["git", "show", f"{candidate_ref}:Cargo.lock"], cwd=ROOT, capture_output=True, check=True,
        ).stdout
        candidate_tree = subprocess.run(
            ["git", "rev-parse", f"{candidate_ref}:{jq_benchmark.UNICORN_VENDOR_PATH}"],
            cwd=ROOT, capture_output=True, check=True,
        ).stdout.decode("ascii").strip()
        base_meta = {
            "source_sha": manifest["baseline_runtime"]["revision"],
            "binary_sha256": hashlib.sha256(baseline.read_bytes()).hexdigest(),
            "lockfile_sha256": manifest["baseline_runtime"]["lockfile_sha256"],
            "unicorn_source": manifest["baseline_runtime"]["unicorn_source"],
            "rustc_version": "rustc 1.90.0 (test)", "c_compiler_version": "cc test",
            "build_command": ["cargo", "build", "--release", "--locked"],
            "target_triple": "x86_64-unknown-linux-gnu", "host": "linux-x86_64",
        }
        candidate_meta = {
            "source_sha": candidate_ref,
            "binary_sha256": hashlib.sha256(candidate.read_bytes()).hexdigest(),
            "lockfile_sha256": hashlib.sha256(candidate_lock).hexdigest(),
            "unicorn_source": {"kind": "vendored", "version": "2.1.5",
                               "vendor_path": jq_benchmark.UNICORN_VENDOR_PATH,
                               "vendor_tree_oid": candidate_tree},
            "rustc_version": "rustc 1.90.0 (test)", "c_compiler_version": "cc test",
            "build_command": ["cargo", "build", "--release", "--locked"],
            "target_triple": "x86_64-unknown-linux-gnu", "host": "linux-x86_64",
        }
        native_identity = {"role": "native", "executable_sha256": manifest["asset_records"]["linux-native"]["sha256"],
                           "asset_revision_identifier": manifest["jq_source_commit"], "version_output": "jq-1.8.1",
                           "distributable_filename": "jq"}
        host = {"platform": "Linux", "architecture": "x86_64", "runner_label": "fixture",
                "runner_image_version": "fixture", "cpu_model": "fixture CPU", "logical_cpu_count": 1,
                "os_version": "fixture OS", "workflow_run_id": "1", "job_id": "collect-test",
                "runner_instance_id": "fixture-runner"}
        calls = []

        def execute(command, cwd, env, input_file, stdout_path, stderr_path, timeout):
            executable = command[0]
            role = "native" if Path(executable) == native.resolve() else "baseline" if Path(executable) == baseline.resolve() else "candidate"
            stdout, stderr = expected_stdout, expected_stderr
            exit_status = case["expected_exit_status"]
            if role == "baseline" and mismatch == "stdout":
                stdout = b"wrong stdout\n"
            elif role == "baseline" and mismatch == "stderr":
                stderr = b"wrong stderr\n"
            elif role == "baseline" and mismatch == "exit":
                exit_status += 1
            stdout_path.parent.mkdir(parents=True, exist_ok=True)
            calls.append((role, dict(env), timeout))
            if interrupt_after is not None and len(calls) >= interrupt_after:
                raise KeyboardInterrupt
            stdout_path.write_bytes(stdout)
            stderr_path.write_bytes(stderr)
            return {"duration_ns": len(calls) * 100, "exit_status": exit_status,
                    "execution_status": "completed", "peak_memory_bytes": 1024,
                    "memory_metric": "peak_resident_bytes", "raw_memory_value": 1,
                    "conversion_rule": "fixture bytes", "error": None}

        args = Namespace(manifest=manifest_path, inputs=inputs, native=native, baseline=baseline,
                         candidate=candidate, candidate_ref=candidate_ref, guest=guest, batch="A",
                         report=root / "report")
        build_identities = ("native", "baseline", "candidate")
        metadata_by_dir = {baseline.resolve().parent: base_meta, candidate.resolve().parent: candidate_meta}
        with (mock.patch.object(jq_benchmark, "_load_manifest", return_value=manifest),
              mock.patch.object(jq_benchmark, "verify_input_files", return_value=[]),
              mock.patch.object(jq_benchmark, "host_identity", return_value=host),
              mock.patch.object(jq_benchmark, "read_build_metadata",
                                side_effect=lambda path: metadata_by_dir[Path(path).parent.resolve()]),
              mock.patch.object(jq_benchmark, "executable_identity", return_value=native_identity),
              mock.patch.object(jq_benchmark, "_execute", side_effect=execute)):
            status = jq_benchmark.collect(args)
        results = json.loads((args.report / "results.json").read_text(encoding="utf-8"))
        diagnostic = json.loads((args.report / "diagnostic.json").read_text(encoding="utf-8"))
        self.assertEqual([row["role"] for row in results["executable_identities"]], list(build_identities))
        return status, manifest, results, diagnostic, calls

    def test_collect_records_fixed_phases_all_orders_and_distinct_lockfiles(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            status, manifest, report, diagnostic, calls = self._collect(Path(temp))
        self.assertEqual(0, status, diagnostic)
        identities = {row["role"]: row for row in report["executable_identities"]}
        self.assertEqual(manifest["baseline_runtime"]["lockfile_sha256"], identities["baseline"]["lockfile_sha256"])
        self.assertNotEqual(identities["baseline"]["lockfile_sha256"], identities["candidate"]["lockfile_sha256"])
        self.assertEqual(identities["baseline"]["unicorn_source"]["kind"], "registry")
        self.assertEqual(identities["candidate"]["unicorn_source"]["kind"], "vendored")
        self.assertEqual("passed", report["collection_status"])
        self.assertEqual({"errors": [], "incomplete": []}, diagnostic["report_validation"])
        for phase, expected_count in (("initial", 1), ("warmup", 3), ("measured", 10)):
            for role in ("native", "baseline", "candidate"):
                rows = [sample for sample in report["samples"] if sample["phase"] == phase and sample["role"] == role]
                self.assertEqual(expected_count, len(rows))
        measured_orders = {tuple(sample["execution_order"]) for sample in report["samples"] if sample["phase"] == "measured"}
        self.assertEqual({tuple(order) for order in manifest["sample_policy"]["execution_orders"]}, measured_orders)
        limit = str(manifest["workload_cases"][0]["instruction_limit"])
        baseline_calls = [call for call in calls if call[0] == "baseline"]
        candidate_calls = [call for call in calls if call[0] == "candidate"]
        self.assertEqual(len(baseline_calls), len(candidate_calls))
        self.assertTrue(all(call[1]["RECARVE_INSTRUCTION_LIMIT"] == limit for call in baseline_calls + candidate_calls))
        self.assertTrue(all(call[2] == manifest["workload_cases"][0]["timeout_seconds"] for call in calls))

    def test_collect_preserves_short_startup_timings_and_records_cache_conditions(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            status, _, report, diagnostic, _ = self._collect(Path(temp), case_id="startup-version")
        self.assertEqual(0, status, diagnostic)
        samples = [sample for sample in report["samples"] if sample["case_id"] == "startup-version"]
        self.assertEqual(42, len(samples))  # 1 initial + 3 warm-up + 10 measured, for 3 roles.
        for phase, expected_count in (("initial", 3), ("warmup", 9), ("measured", 30)):
            phase_samples = [sample for sample in samples if sample["phase"] == phase]
            self.assertEqual(expected_count, len(phase_samples))
            self.assertTrue(all(type(sample["duration_ns"]) is int and sample["duration_ns"] > 0
                                for sample in phase_samples))
        initial = next(sample for sample in samples if sample["phase"] == "initial")
        warmup = next(sample for sample in samples if sample["phase"] == "warmup")
        measured = next(sample for sample in samples if sample["phase"] == "measured")
        self.assertIn(initial["duration_ns"], (100, 200, 300))
        self.assertIn(warmup["duration_ns"], (400, 500, 600))
        self.assertGreaterEqual(measured["duration_ns"], 1300)
        self.assertEqual("fresh_process", initial["cache_conditions"]["process"])
        self.assertEqual("uncontrolled_shared_os_cache", initial["cache_conditions"]["filesystem_cache"])
        self.assertFalse(initial["cache_conditions"]["cache_flush"])
        self.assertNotIn("may have warmed", initial["cache_conditions"]["description"])
        self.assertIn("may have warmed", measured["cache_conditions"]["description"])

    def test_collect_retains_exact_stream_and_exit_failures(self) -> None:
        for mismatch in ("stdout", "stderr", "exit"):
            with self.subTest(mismatch=mismatch), tempfile.TemporaryDirectory() as temp:
                status, _, report, diagnostic, _ = self._collect(Path(temp), mismatch)
                self.assertEqual(1, status)
                self.assertEqual("failed", report["collection_status"])
                baseline_samples = [sample for sample in report["samples"]
                                    if sample["role"] == "baseline" and sample["phase"] == "measured"]
                self.assertTrue(all(sample["correctness"] == "failed" for sample in baseline_samples))
                first = baseline_samples[0]
                self.assertTrue((Path(temp) / "report" / first["stdout_path"]).is_file())
                self.assertTrue((Path(temp) / "report" / first["stderr_path"]).is_file())
                self.assertIsNotNone(first["stdout_sha256"])
                self.assertIsNotNone(first["stderr_sha256"])
                if mismatch == "exit":
                    self.assertNotEqual(0, first["exit_status"])
                self.assertIn("filter-small", diagnostic["failed_cases"])

    def test_interrupted_collection_is_incremental_and_retry_needs_new_directory(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            with self.assertRaises(KeyboardInterrupt):
                self._collect(root, interrupt_after=2)
            results_path = root / "report" / "results.json"
            partial = json.loads(results_path.read_text(encoding="utf-8"))
            self.assertEqual("running", partial["collection_status"])
            self.assertEqual(["filter-small"], partial["cases"])
            self.assertEqual(1, len(partial["samples"]))
            validation = jq_benchmark_stats.validate_measurement_batch(
                partial, json.loads((root / "manifest.json").read_text(encoding="utf-8")), root / "report",
            )
            self.assertTrue(validation["incomplete"])
            with self.assertRaisesRegex(ValueError, "report directory must be new"):
                self._collect(root)


if __name__ == "__main__":
    unittest.main()
