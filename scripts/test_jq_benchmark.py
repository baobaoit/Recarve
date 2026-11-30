"""Focused contract tests for jq benchmark manifests."""

import copy
import hashlib
import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest import mock

import jq_benchmark


ROOT = Path(__file__).resolve().parents[1]
DRAFT = ROOT / "benchmarks/jq/draft.json"


class ManifestTests(unittest.TestCase):
    def setUp(self) -> None:
        self.manifest = json.loads(DRAFT.read_text(encoding="utf-8"))

    def test_draft_has_required_coverage(self) -> None:
        self.assertEqual([], jq_benchmark.validate_manifest(self.manifest))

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

    def test_executable_hash_is_checked_before_version_execution(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "jq"
            path.write_text("#!/bin/sh\necho jq-1.8.1\n")
            path.chmod(0o755)
            expected = hashlib.sha256(path.read_bytes()).hexdigest()
            identity = jq_benchmark.executable_identity(path, role="native", expected_sha256=expected,
                version_args=["--version"], jq_version="jq-1.8.1", asset_or_revision="pinned-test")
            self.assertEqual(expected, identity["executable_sha256"])
            with self.assertRaisesRegex(ValueError, "SHA-256 mismatch"):
                jq_benchmark.executable_identity(path, role="native", expected_sha256="0" * 64,
                    version_args=["--version"], jq_version="jq-1.8.1", asset_or_revision="pinned-test")

    def test_host_and_comparison_environment_are_captured(self) -> None:
        host = jq_benchmark.host_identity()
        self.assertIn(host["architecture"], ("x86_64", "AMD64"))
        environment = jq_benchmark.comparison_environment(self.manifest)
        self.assertEqual("C", environment["LC_ALL"])
        self.assertEqual("UTC", environment["TZ"])


if __name__ == "__main__":
    unittest.main()
