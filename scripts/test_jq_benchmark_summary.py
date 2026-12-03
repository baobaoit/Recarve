import json
import hashlib
from pathlib import Path
import shutil
import tempfile
import uuid
import unittest
from unittest.mock import patch

import jq_benchmark
from jq_benchmark_summary import summarize
from test_jq_benchmark_stats import add_case_samples, fixture


class BenchmarkSummaryTests(unittest.TestCase):
    def test_cli_reports_startup_from_serialized_batch_artifacts(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            report, seed = fixture()
            draft = Path(__file__).resolve().parents[1] / "benchmarks/jq/draft.json"
            manifest = json.loads(draft.read_text(encoding="utf-8"))
            manifest.update(state="frozen", jq_source_commit=seed["jq_source_commit"],
                            baseline_runtime=seed["baseline_runtime"],
                            sample_policy=seed["sample_policy"],
                            calibration_evidence_references=[{"host": "synthetic"}])
            manifest["asset_records"].update(seed["asset_records"])
            output_hash = hashlib.sha256(b"output\n").hexdigest()
            empty_hash = hashlib.sha256(b"").hexdigest()
            for case in manifest["workload_cases"]:
                case["reference_hashes"] = {"stdout_sha256": output_hash, "stderr_sha256": empty_hash}
            manifest["manifest_id"] = jq_benchmark.manifest_id(manifest)
            manifest_path = root / "manifest.json"
            manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
            directory = root / "linux-A"
            report.update(manifest_id=manifest["manifest_id"], manifest_sha256=jq_benchmark._sha(manifest_path),
                          cases=[case["case_id"] for case in manifest["workload_cases"]], samples=[],
                          calibration_evidence_references=manifest["calibration_evidence_references"])
            for case in manifest["workload_cases"]:
                factors = {"native": 1, "baseline": 2, "candidate": 2} if case["category"] == "startup" else {
                    "native": 1, "baseline": 4, "candidate": 1,
                }
                add_case_samples(report, case, [100] * 10, factors)
            for sample in report["samples"]:
                for stream, contents, digest in (("stdout", b"output\n", output_hash), ("stderr", b"", empty_hash)):
                    path = directory / sample[f"{stream}_path"]
                    path.parent.mkdir(parents=True, exist_ok=True)
                    path.write_bytes(contents)
                    sample[f"{stream}_sha256"] = digest
            (directory / "results.json").write_text(json.dumps(report), encoding="utf-8")
            second = root / "linux-B"
            shutil.copytree(directory, second)
            report.update(report_id=str(uuid.uuid4()), batch_id="B")
            report["host"]["runner_instance_id"] = "fixture-runner-b"
            for sample in report["samples"]:
                sample["batch_id"] = "B"
            (second / "results.json").write_text(json.dumps(report), encoding="utf-8")
            result = root / "comparison"
            code = jq_benchmark.main([
                "summarize", "--manifest", str(manifest_path),
                "--report", str(directory), "--report", str(second),
                "--compatibility", str(root / "missing-index.json"), "--output", str(result),
            ])
            self.assertEqual(2, code)
            comparison = json.loads((result / "comparison.json").read_text(encoding="utf-8"))
            self.assertEqual("inconclusive", comparison["acceptance_status"])
            linux = comparison["hosts"]["linux"]
            self.assertEqual("passed", linux["status"])
            self.assertAlmostEqual(4.0, linux["batches"]["A"]["processing_speedup_geometric_mean"])
            startup = linux["startup"]["A"]["cases"]["startup-version"]
            self.assertAlmostEqual(0.0001, startup["candidate_native_added_ms"])
            self.assertEqual(1, startup["roles"]["native"]["initial"]["valid_samples"])
            self.assertEqual(3, startup["roles"]["native"]["warmup"]["valid_samples"])
            self.assertEqual(10, startup["roles"]["native"]["measured"]["valid_samples"])

    @staticmethod
    def write_manifest(path):
        manifest = {"schema_version": 1, "state": "frozen", "workload_cases": []}
        canonical = json.dumps(manifest, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode()
        manifest["manifest_id"] = hashlib.sha256(canonical).hexdigest()
        path.write_text(json.dumps(manifest), encoding="utf-8")

    def test_missing_host_batches_are_inconclusive_and_fail_closed(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            manifest_path = root / "manifest.json"
            self.write_manifest(manifest_path)
            report_path = root / "linux-A.json"
            report_path.write_text(json.dumps({"batch_id": "A", "host": {"platform": "Linux"}}), encoding="utf-8")
            output = root / "out"
            code = summarize(manifest_path, [report_path], root / "missing-compat.json", output)
            self.assertEqual(2, code)
            comparison = json.loads((output / "comparison.json").read_text(encoding="utf-8"))
            self.assertEqual("inconclusive", comparison["acceptance_status"])
            self.assertEqual("inconclusive", comparison["compatibility"]["status"])
            self.assertTrue(any("exactly one A and one B" in reason for reason in comparison["inconclusive_reasons"]))
            self.assertTrue((output / "summary.md").is_file())

    def test_compatibility_failure_is_preserved_as_failed(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            manifest_path = root / "manifest.json"
            self.write_manifest(manifest_path)
            output = root / "out"
            code = summarize(manifest_path, [], root / "compat.json", output,
                             lambda *_args, **_kwargs: {"status": "failed", "reasons": ["baseline regression"]})
            comparison = json.loads((output / "comparison.json").read_text(encoding="utf-8"))
            self.assertEqual(1, code)
            self.assertEqual("failed", comparison["acceptance_status"])
            self.assertIn("compatibility: baseline regression", comparison["failed_reasons"])

    def test_three_host_matrix_passes_gates_at_exact_boundaries(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            manifest_path = root / "manifest.json"
            manifest = {"schema_version": 1, "state": "frozen", "workload_cases": [
                {"case_id": "filter-large", "category": "filter", "size_class": "large"}]}
            manifest["manifest_id"] = hashlib.sha256(json.dumps(manifest, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode()).hexdigest()
            manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
            digest = hashlib.sha256(manifest_path.read_bytes()).hexdigest()
            paths = []
            for platform in ("Linux", "Windows", "Darwin"):
                for batch in ("A", "B"):
                    path = root / f"{platform}-{batch}.json"
                    path.write_text(json.dumps({"batch_id": batch, "manifest_sha256": digest,
                                                "host": {"platform": platform},
                                                "executable_identities": [{"role": "candidate", "full_source_sha": "a" * 40}]}), encoding="utf-8")
                    paths.append(path)
            diagnostic = {"status": "passed", "failed_cases": [], "cases": {"filter-large": {
                "status": "passed", "size_class": "large", "ratios": {
                    "candidate_baseline_time_ratio": 1.10,
                    "candidate_baseline_memory_ratio": 1.20,
                    "candidate_native_slowdown": 3.0}}},
                "processing_speedup_geometric_mean": 2.0}
            pair = {"status": "passed", "errors": [], "incomplete_reasons": [], "failed_cases": [], "stability": {},
                    "batches": {"A": diagnostic, "B": diagnostic}}
            with patch("jq_benchmark_summary.validate_batch_pair", return_value=pair), \
                 patch("jq_benchmark_summary.summarize_startup", return_value={"status": "passed", "cases": {}, "mean_added_ms": 0}):
                output = root / "out"
                code = summarize(manifest_path, paths, root / "compat", output,
                                 lambda *_args, **_kwargs: {"status": "passed", "reasons": [], "coverage": {}})
            result = json.loads((output / "comparison.json").read_text(encoding="utf-8"))
            self.assertEqual(0, code)
            self.assertEqual("passed", result["acceptance_status"])
            self.assertEqual(6, len(result["input_reports"]))
            self.assertEqual("passed", result["hosts"]["linux"]["batches"]["A"]["cases"]["filter-large"]["memory_gate"])
            self.assertEqual("passed", result["hosts"]["linux"]["batches"]["A"]["cases"]["filter-large"]["time_gate"])

    def test_equal_timing_matrix_fails_processing_speedup_gate(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            manifest_path = root / "manifest.json"
            manifest = {"schema_version": 1, "state": "frozen", "workload_cases": [
                {"case_id": "filter-small", "category": "filter", "size_class": "small"}]}
            manifest["manifest_id"] = hashlib.sha256(json.dumps(manifest, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode()).hexdigest()
            manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
            digest = hashlib.sha256(manifest_path.read_bytes()).hexdigest()
            paths = []
            for platform in ("Linux", "Windows", "Darwin"):
                for batch in ("A", "B"):
                    path = root / f"{platform}-{batch}.json"
                    path.write_text(json.dumps({"batch_id": batch, "manifest_sha256": digest,
                                                "host": {"platform": platform},
                                                "executable_identities": [{"role": "candidate", "full_source_sha": "b" * 40}]}), encoding="utf-8")
                    paths.append(path)
            diagnostic = {"status": "passed", "failed_cases": [], "cases": {"filter-small": {
                "status": "passed", "size_class": "small", "ratios": {"candidate_baseline_time_ratio": 1.0,
                                                                            "candidate_baseline_memory_ratio": None,
                                                                            "candidate_native_slowdown": 1.0}}},
                "processing_speedup_geometric_mean": 1.0}
            pair = {"status": "passed", "errors": [], "incomplete_reasons": [], "failed_cases": [], "stability": {},
                    "batches": {"A": diagnostic, "B": diagnostic}}
            with patch("jq_benchmark_summary.validate_batch_pair", return_value=pair), \
                 patch("jq_benchmark_summary.summarize_startup", return_value={"status": "passed", "cases": {}, "mean_added_ms": 0}):
                output = root / "out"
                code = summarize(manifest_path, paths, root / "compat", output,
                                 lambda *_args, **_kwargs: {"status": "passed", "reasons": [], "coverage": {}})
            result = json.loads((output / "comparison.json").read_text(encoding="utf-8"))
            self.assertEqual(1, code)
            self.assertEqual("failed", result["acceptance_status"])
            self.assertEqual("failed", result["hosts"]["linux"]["batches"]["A"]["processing_speedup_gate"])


if __name__ == "__main__":
    unittest.main()
