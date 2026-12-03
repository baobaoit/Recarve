"""Focused tests for the acceptance compatibility-index reader."""

import hashlib
import json
from pathlib import Path
import tempfile
import unittest

import jq_compat
from jq_benchmark_compat import validate_compatibility_index


BASE = "1" * 40
CANDIDATE = "2" * 40
REFERENCE = "3" * 40


class CompatibilityIndexTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.manifest = {
            "baseline_runtime": {"revision": BASE},
            "asset_records": {"guest": {"sha256": jq_compat.JQ_SHA256}},
            "workload_cases": [],
        }
        self.hosts = ("linux", "windows", "intel-macos")
        self.dirs = {}
        for host in self.hosts:
          for role in ("baseline", "candidate"):
            directory = self.root / host / role
            directory.mkdir(parents=True)
            self.dirs[(host, role)] = directory
        self.reference_dir = self.root / "reference"
        self.reference_dir.mkdir()
        for role, directory in [("reference", self.reference_dir), *[(f"{h}-{r}", d) for (h, r), d in self.dirs.items()]]:
            results = {
                "runner": "Darwin arm64" if role == "reference" else {
                    "linux": "Linux x86_64", "windows": "Windows AMD64", "intel-macos": "Darwin x86_64"
                }[next(host for host in self.hosts if role.startswith(host + "-"))],
                "binary_sha256": jq_compat.JQ_SHA256,
                "suite_commit": jq_compat.SOURCE_COMMIT,
                "results": {},
            }
            for name in jq_compat.SUITES:
                results["results"][name] = {"status": "completed", "exit": 0, "seconds": 1}
            for name in jq_compat.CASES:
                code = {"compile-error": 3, "exit-status": 7}.get(name, 0)
                results["results"][name] = {"status": "completed", "exit": code, "seconds": 0.1}
                for stream in ("stdout", "stderr"):
                    (directory / f"{name}.{stream}").write_bytes(f"{name}:{stream}\n".encode())
            (directory / "results.json").write_text(json.dumps(results), encoding="utf-8")
            runtime_ref = REFERENCE if role == "reference" else BASE if role.endswith("-baseline") else CANDIDATE
            digest = hashlib.sha256()
            for item in sorted(p for p in directory.rglob("*") if p.is_file()):
                digest.update(item.relative_to(directory).as_posix().encode())
                digest.update(b"\0")
                digest.update(item.read_bytes())
            metadata = {"schema_version": 1, "runtime_ref": runtime_ref, "results_sha256": digest.hexdigest()}
            if role != "reference":
                metadata["binary_sha256"] = jq_compat.JQ_SHA256
            (directory / "runtime-metadata.json").write_text(json.dumps(metadata), encoding="utf-8")
        self.index = {
            "schema_version": 1,
            "baseline_revision": BASE,
            "candidate_revision": CANDIDATE,
            "guest_sha256": jq_compat.JQ_SHA256,
            "reference": {"revision": REFERENCE, "guest_sha256": jq_compat.JQ_SHA256, "path": "reference"},
            "reports": {host: {role: {"revision": BASE if role == "baseline" else CANDIDATE,
                                      "path": f"{host}/{role}"} for role in ("baseline", "candidate")}
                        for host in self.hosts},
        }
        self.path = self.root / "index.json"
        self.write_index()

    def tearDown(self):
        self.temp.cleanup()

    def write_index(self):
        self.path.write_text(json.dumps(self.index), encoding="utf-8")

    def refresh_metadata(self, directory, runtime_ref):
        digest = hashlib.sha256()
        for item in sorted(p for p in directory.rglob("*") if p.is_file() and p.name != "runtime-metadata.json"):
            digest.update(item.relative_to(directory).as_posix().encode())
            digest.update(b"\0")
            digest.update(item.read_bytes())
        metadata = {"schema_version": 1, "runtime_ref": runtime_ref, "results_sha256": digest.hexdigest(),
                    "binary_sha256": jq_compat.JQ_SHA256}
        (directory / "runtime-metadata.json").write_text(json.dumps(metadata), encoding="utf-8")

    def validate(self):
        return validate_compatibility_index(self.path, self.manifest, candidate_revision=CANDIDATE)

    def test_complete_reports_pass_and_record_full_coverage(self):
        result = self.validate()
        self.assertEqual(result["status"], "passed")
        self.assertEqual(result["coverage"]["hosts"]["linux"]["reports"]["baseline"]["groups"], len(jq_compat.SUITES))
        self.assertEqual(result["coverage"]["hosts"]["linux"]["reports"]["baseline"]["cases"], len(jq_compat.CASES))
        self.assertEqual(len(result["coverage"]["hosts"]["linux"]["reports"]["baseline"]["results_sha256"]), 64)

    def test_candidate_regression_fails(self):
        report_path = self.dirs[("linux", "candidate")] / "results.json"
        report = json.loads(report_path.read_text())
        report["results"]["jqtest"]["exit"] = 1
        report_path.write_text(json.dumps(report))
        self.refresh_metadata(report_path.parent, CANDIDATE)
        result = self.validate()
        self.assertEqual(result["status"], "failed")
        self.assertTrue(any("group regression: jqtest" in reason for reason in result["reasons"]))

    def test_preexisting_baseline_group_failure_remains_visible(self):
        ref_path = self.reference_dir / "results.json"
        ref = json.loads(ref_path.read_text())
        ref["results"]["jqtest"]["exit"] = 1
        ref_path.write_text(json.dumps(ref))
        self.refresh_metadata(self.reference_dir, REFERENCE)
        base_path = self.dirs[("linux", "baseline")] / "results.json"
        base = json.loads(base_path.read_text())
        base["results"]["jqtest"]["exit"] = 1
        base_path.write_text(json.dumps(base))
        self.refresh_metadata(base_path.parent, BASE)
        result = self.validate()
        self.assertEqual(result["status"], "passed")
        self.assertIn({"kind": "group", "id": "jqtest"}, result["coverage"]["hosts"]["linux"]["existing_gaps"])

    def test_candidate_case_nonzero_exit_is_regression(self):
        report_path = self.dirs[("linux", "candidate")] / "results.json"
        report = json.loads(report_path.read_text())
        report["results"]["json-field"]["exit"] = 1
        report_path.write_text(json.dumps(report))
        self.refresh_metadata(report_path.parent, CANDIDATE)
        result = self.validate()
        self.assertEqual(result["status"], "failed")
        self.assertTrue(any("case regression: json-field" in reason for reason in result["reasons"]))

    def test_missing_host_pair_is_inconclusive(self):
        del self.index["reports"]["windows"]
        self.write_index()
        result = self.validate()
        self.assertEqual(result["status"], "inconclusive")
        self.assertTrue(any("missing compatibility reports for host windows" in reason for reason in result["reasons"]))

    def test_identity_mismatch_is_inconclusive(self):
        self.index["candidate_revision"] = "4" * 40
        self.write_index()
        result = self.validate()
        self.assertEqual(result["status"], "inconclusive")
        self.assertTrue(any("candidate_revision does not match" in reason for reason in result["reasons"]))

    def test_raw_output_difference_fails_even_when_exit_matches(self):
        (self.dirs[("linux", "candidate")] / "json-field.stdout").write_bytes(b"different\n")
        self.refresh_metadata(self.dirs[("linux", "candidate")], CANDIDATE)
        result = self.validate()
        self.assertEqual(result["status"], "failed")
        self.assertTrue(any("case regression: json-field" in reason for reason in result["reasons"]))

    def test_missing_raw_output_is_inconclusive(self):
        (self.dirs[("linux", "candidate")] / "json-field.stderr").unlink()
        result = self.validate()
        self.assertEqual(result["status"], "inconclusive")
        self.assertTrue(any("results_sha256 mismatch" in reason for reason in result["reasons"]))

    def test_portable_reference_artifacts_must_match_manifest_and_digest(self):
        data = b"expected\n"
        digest = hashlib.sha256(data).hexdigest()
        ref = self.root / "ref.stdout"
        ref.write_bytes(data)
        self.manifest["workload_cases"] = [{
            "case_id": "portable-case", "reference_kind": "portable",
            "expected_exit_status": 0,
            "reference_hashes": {"stdout_sha256": digest, "stderr_sha256": digest},
        }]
        err = self.root / "ref.stderr"
        err.write_bytes(data)
        self.index["benchmark_references"] = {"portable-case": {
            "revision": REFERENCE,
            "exit_status": 0,
            "stdout_path": "ref.stdout", "stdout_sha256": digest,
            "stderr_path": "ref.stderr", "stderr_sha256": digest,
        }}
        self.write_index()
        result = self.validate()
        self.assertEqual(result["status"], "passed")
        self.assertTrue(result["coverage"]["benchmark_references"]["portable-case"])


if __name__ == "__main__":
    unittest.main()
