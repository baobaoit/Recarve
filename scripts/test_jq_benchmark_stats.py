import hashlib
import tempfile
from pathlib import Path
import unittest
import uuid

from jq_benchmark_stats import diagnose_batch, summarize_startup, validate_batch_pair, validate_measurement_batch


ORDERS = [
    ["native", "baseline", "candidate"],
    ["native", "candidate", "baseline"],
    ["baseline", "native", "candidate"],
    ["baseline", "candidate", "native"],
    ["candidate", "native", "baseline"],
    ["candidate", "baseline", "native"],
]
BASELINE_UNICORN = {"kind": "registry", "version": "2.1.5", "registry_checksum": "9" * 64}
CANDIDATE_UNICORN = {"kind": "vendored", "version": "2.1.5", "vendor_path": "vendor/unicorn-engine-sys-2.1.5",
                     "vendor_tree_oid": "8" * 40}


def fixture(durations=(100, 200, 300, 400, 500, 600, 700, 800, 900, 1000)):
    cases = [{"case_id": "filter-small", "category": "filter", "size_class": "small"}]
    policy = {"initial": 1, "warmup": 3, "measured": 10, "execution_orders": ORDERS}
    manifest = {"manifest_id": "m1", "jq_source_commit": "d" * 40,
                "asset_records": {"guest": {"sha256": "e" * 64}, "linux-native": {"sha256": "a" * 64}},
                "baseline_runtime": {"revision": "b" * 40, "lockfile_sha256": "c" * 64,
                                     "unicorn_source": BASELINE_UNICORN},
                "workload_cases": cases, "sample_policy": policy}
    host = {"platform": "Linux", "architecture": "x86_64", "runner_label": "fixture",
            "runner_image_version": "fixture", "cpu_model": "fixture CPU", "logical_cpu_count": 1,
            "os_version": "fixture OS", "workflow_run_id": None, "job_id": None,
            "runner_instance_id": "fixture-runner", "measurement_environment": {}}
    identities = [
        {"role": "native", "executable_sha256": "a" * 64, "asset_revision_identifier": "d" * 40,
         "version_output": "jq-1.8.1", "distributable_filename": "jq"},
        {"role": "baseline", "executable_sha256": "b" * 64, "asset_revision_identifier": "b" * 40,
         "version_output": "recarve baseline", "jq_guest_sha256": "e" * 64, "full_source_sha": "b" * 40,
         "lockfile_sha256": "c" * 64, "rust_c_compiler_versions": {"rustc": "rustc 1.90.0", "c_compiler": "cc"},
         "build_profile_and_flags": ["cargo", "build", "--release", "--locked"], "target_triple": "x86_64-unknown-linux-gnu",
         "distributable_filename": "recarve", "unicorn_source": BASELINE_UNICORN},
        {"role": "candidate", "executable_sha256": "f" * 64, "asset_revision_identifier": "f" * 40,
         "version_output": "recarve candidate", "jq_guest_sha256": "e" * 64, "full_source_sha": "f" * 40,
         "lockfile_sha256": "4" * 64, "rust_c_compiler_versions": {"rustc": "rustc 1.90.0", "c_compiler": "cc"},
         "build_profile_and_flags": ["cargo", "build", "--release", "--locked"], "target_triple": "x86_64-unknown-linux-gnu",
         "distributable_filename": "recarve", "unicorn_source": CANDIDATE_UNICORN},
    ]
    report = {"schema_version": 1, "report_id": str(uuid.uuid4()), "manifest_id": "m1", "manifest_sha256": "6" * 64,
              "host": host, "executable_identities": identities, "batch_id": "A", "sample_policy": policy,
              "cases": ["filter-small"], "calibration_evidence_references": [], "samples": [],
              "setup_failures": [], "compatibility_evidence_references": [], "collection_status": "passed",
              "created_at": "2026-01-01T00:00:00Z"}
    add_case_samples(report, cases[0], durations, {"native": 2, "baseline": 3, "candidate": 1})
    return report, manifest


def add_case_samples(report, case, durations, factors):
    policy = report["sample_policy"]
    for phase, count in (("initial", 1), ("warmup", policy["warmup"]), ("measured", policy["measured"])):
        for round_index in range(count):
            order = ORDERS[round_index % len(ORDERS)]
            for role in order:
                base_duration = durations[round_index] if phase == "measured" else 100
                report["samples"].append({
                    "sample_id": f"{case['case_id']}-{role}-{phase}-{round_index:03d}",
                    "case_id": case["case_id"], "role": role, "batch_id": report["batch_id"],
                    "phase": phase, "round_index": round_index, "execution_order": order,
                    "started_at": "2026-01-01T00:00:00Z", "duration_ns": base_duration * factors[role],
                    "exit_status": 0, "stdout_path": f"artifacts/{case['case_id']}/{role}/{case['case_id']}-{role}-{phase}-{round_index:03d}.stdout",
                    "stderr_path": f"artifacts/{case['case_id']}/{role}/{case['case_id']}-{role}-{phase}-{round_index:03d}.stderr",
                    "stdout_sha256": "7" * 64, "stderr_sha256": "8" * 64,
                    "correctness": "passed", "execution_status": "completed", "error_details": None,
                    "peak_memory_bytes": 100 if role == "baseline" else 120 if role == "candidate" else 90,
                    "memory_metric": "peak_resident_bytes"})


class BenchmarkStatsTests(unittest.TestCase):
    def test_startup_summary_separates_initial_and_warmed_samples(self):
        report, manifest = fixture()
        case = {"case_id": "startup-version", "category": "startup", "size_class": "startup"}
        manifest["workload_cases"].append(case)
        report["cases"].append(case["case_id"])
        add_case_samples(report, case, [100] * 10, {"native": 1, "baseline": 10, "candidate": 10})
        # Startup initial and warm-up times remain visible independently of measured timing.
        for sample in report["samples"]:
            if sample["case_id"] == case["case_id"] and sample["phase"] == "initial":
                sample["duration_ns"] = {"native": 10, "baseline": 100, "candidate": 130}[sample["role"]]
            elif sample["case_id"] == case["case_id"] and sample["phase"] == "warmup":
                sample["duration_ns"] = {"native": 20, "baseline": 120, "candidate": 140}[sample["role"]]
        result = summarize_startup(report, manifest)
        summary = result["cases"]["startup-version"]
        self.assertEqual("passed", result["status"])
        self.assertEqual(10, summary["roles"]["native"]["initial"]["median_ns"])
        self.assertEqual(20, summary["roles"]["native"]["warmup"]["median_ns"])
        self.assertEqual(1000, summary["roles"]["baseline"]["measured"]["median_ns"])
        self.assertEqual(0.0009, summary["candidate_native_added_ms"])
        self.assertNotIn("startup-version", diagnose_batch(report, manifest)["processing_speedup_coverage"]["missing_cases"])

    def test_pair_validation_accepts_exact_ten_percent_drift_and_identity_match(self):
        report_a, manifest = fixture(durations=(100,) * 10)
        report_b = {**report_a, "report_id": str(uuid.uuid4()), "batch_id": "B",
                    "host": {**report_a["host"], "runner_instance_id": "second-runner"},
                    "samples": [dict(sample, batch_id="B") for sample in report_a["samples"]]}
        for sample in report_b["samples"]:
            if sample["phase"] == "measured":
                sample["duration_ns"] = int(sample["duration_ns"] * (1.1 if sample["role"] == "candidate" else 1))
        result = validate_batch_pair(report_a, report_b, manifest)
        self.assertEqual("passed", result["status"], result)
        self.assertAlmostEqual(0.1, result["stability"]["filter-small"]["candidate"]["drift"])
        self.assertEqual("passed", result["stability"]["filter-small"]["candidate"]["status"])

    def test_pair_validation_rejects_vendor_or_executable_identity_change(self):
        report_a, manifest = fixture()
        report_b = {**report_a, "report_id": str(uuid.uuid4()), "batch_id": "B",
                    "samples": [dict(sample, batch_id="B") for sample in report_a["samples"]],
                    "executable_identities": [dict(item) for item in report_a["executable_identities"]]}
        candidate = report_b["executable_identities"][2]
        candidate["executable_sha256"] = "1" * 64
        candidate["unicorn_source"] = {**candidate["unicorn_source"], "vendor_tree_oid": "2" * 40}
        result = validate_batch_pair(report_a, report_b, manifest)
        self.assertEqual("inconclusive", result["status"])
        self.assertTrue(any("executable identities differ" in message for message in result["errors"]))

    def test_pair_validation_marks_missing_samples_and_unstable_medians_inconclusive(self):
        report_a, manifest = fixture(durations=(100,) * 10)
        report_b = {**report_a, "report_id": str(uuid.uuid4()), "batch_id": "B",
                    "samples": [dict(sample, batch_id="B") for sample in report_a["samples"]]}
        candidate_rows = [sample for sample in report_b["samples"] if sample["role"] == "candidate"
                          and sample["phase"] == "measured"]
        for sample in candidate_rows:
            sample["duration_ns"] = 112
        report_b["samples"].remove(candidate_rows[-1])
        result = validate_batch_pair(report_a, report_b, manifest)
        self.assertEqual("inconclusive", result["status"])
        self.assertTrue(any("incomplete round" in reason for reason in result["incomplete_reasons"]))
        self.assertIsNone(result["stability"]["filter-small"]["candidate"]["drift"])
        report_b["samples"].append(candidate_rows[-1])
        result = validate_batch_pair(report_a, report_b, manifest)
        self.assertEqual("inconclusive", result["status"])
        self.assertTrue(any("batch drift exceeds 10%" in reason for reason in result["incomplete_reasons"]))

    def test_medians_nearest_rank_and_exact_ratios(self):
        report, manifest = fixture()
        result = diagnose_batch(report, manifest)
        case = result["cases"]["filter-small"]
        self.assertEqual(case["roles"]["candidate"]["median_ns"], 550)
        self.assertEqual(case["roles"]["candidate"]["p95_ns"], 1000)
        self.assertEqual(case["ratios"]["speedup"], 3)
        self.assertEqual(case["ratios"]["candidate_baseline_time_ratio"], 1 / 3)
        self.assertEqual(case["ratios"]["candidate_native_slowdown"], 0.5)
        self.assertEqual(case["ratios"]["candidate_baseline_memory_ratio"], 1.2)
        self.assertEqual(case["status"], "passed")

    def test_identical_role_timings_keep_distinct_valid_executable_metadata(self):
        report, manifest = fixture()
        for sample in report["samples"]:
            if sample["phase"] == "measured":
                sample["duration_ns"] = 777
        result = diagnose_batch(report, manifest)
        self.assertEqual(result["cases"]["filter-small"]["ratios"]["speedup"], 1)
        self.assertEqual(result["report_validation"], {"errors": [], "incomplete": []})
        identities = {row["role"]: row for row in report["executable_identities"]}
        self.assertEqual(set(identities), {"native", "baseline", "candidate"})
        self.assertEqual(len({row["executable_sha256"] for row in identities.values()}), 3)

    def test_missing_and_failed_samples_are_visible(self):
        report, manifest = fixture()
        row = next(s for s in report["samples"] if s["role"] == "candidate" and s["phase"] == "measured" and s["round_index"] == 0)
        row["execution_status"] = "timeout"
        report["samples"] = [s for s in report["samples"] if not (s["role"] == "baseline" and s["phase"] == "measured" and s["round_index"] == 0)]
        result = diagnose_batch(report, manifest)
        case = result["cases"]["filter-small"]
        self.assertEqual(case["status"], "inconclusive")
        self.assertEqual(case["roles"]["candidate"]["failed_samples"][0]["execution_status"], "timeout")
        self.assertEqual(case["roles"]["baseline"]["coverage"], "incomplete")
        self.assertNotIn("filter-small", result["failed_cases"])

    def test_completed_correctness_failure_is_failed_and_preserved(self):
        report, manifest = fixture()
        row = next(s for s in report["samples"] if s["role"] == "candidate" and s["phase"] == "measured")
        row["correctness"] = "failed"
        row["error_details"] = "stdout differs from the reference"
        result = diagnose_batch(report, manifest)
        self.assertEqual(result["status"], "failed")
        self.assertEqual(result["cases"]["filter-small"]["roles"]["candidate"]["failed_samples"][0]["error"],
                         "stdout differs from the reference")

    def test_invalid_denominators_and_peak_metrics(self):
        report, manifest = fixture()
        for sample in report["samples"]:
            if sample["role"] == "candidate":
                sample["duration_ns"] = 0
            if sample["role"] == "baseline":
                sample["memory_metric"] = "different metric"
        result = diagnose_batch(report, manifest)
        ratios = result["cases"]["filter-small"]["ratios"]
        self.assertIsNone(ratios["speedup"])
        self.assertIn("invalid", ratios["speedup_error"])
        self.assertIsNone(ratios["candidate_baseline_memory_ratio"])
        self.assertEqual(result["cases"]["filter-small"]["status"], "inconclusive")

    def test_large_case_requires_comparable_valid_memory_metrics(self):
        report, manifest = fixture()
        manifest["workload_cases"][0]["size_class"] = "large"
        for sample in report["samples"]:
            if sample["role"] == "candidate":
                sample["peak_memory_bytes"] = None
                sample["memory_metric"] = None
        result = diagnose_batch(report, manifest)
        self.assertEqual(result["cases"]["filter-small"]["status"], "inconclusive")
        self.assertIsNone(result["cases"]["filter-small"]["ratios"]["candidate_baseline_memory_ratio"])

    def test_duplicate_measured_ids_and_rounds_are_incomplete(self):
        report, manifest = fixture()
        candidate = [s for s in report["samples"] if s["role"] == "candidate" and s["phase"] == "measured"]
        candidate[1]["sample_id"] = candidate[0]["sample_id"]
        candidate[1]["round_index"] = candidate[0]["round_index"]
        result = diagnose_batch(report, manifest)
        role = result["cases"]["filter-small"]["roles"]["candidate"]
        self.assertEqual(len(role["duplicate_sample_ids"]), 1)
        self.assertEqual(role["duplicate_round_indices"], [0])
        self.assertEqual(role["coverage"], "incomplete")
        self.assertIsNone(result["processing_speedup_geometric_mean"])
        report["cases"].append("filter-small")
        self.assertEqual(diagnose_batch(report, manifest)["duplicate_report_cases"], ["filter-small"])

    def test_report_validation_handles_duplicate_ids_outside_measured_and_malformed_inventory(self):
        report, manifest = fixture()
        duplicate = next(s for s in report["samples"] if s["role"] == "candidate" and s["phase"] == "measured" and s["round_index"] == 0)
        report["samples"].append({**duplicate, "phase": "warmup"})
        report["cases"] = [{"unexpected": "unhashable inventory entry"}]
        result = diagnose_batch(report, manifest)
        self.assertEqual(result["duplicate_sample_ids"], [duplicate["sample_id"]])
        self.assertEqual(result["cases"]["filter-small"]["roles"]["candidate"]["coverage"], "incomplete")
        self.assertIn("<case_inventory>", result["incomplete_cases"])

    def test_interrupted_report_retains_incomplete_round_details(self):
        report, manifest = fixture()
        report["collection_status"] = "running"
        report["samples"].remove(next(s for s in report["samples"] if s["role"] == "candidate"
                                       and s["phase"] == "measured" and s["round_index"] == 4))
        validation = validate_measurement_batch(report, manifest)
        self.assertEqual(validation["errors"], [])
        self.assertTrue(any("filter-small/measured/4" in item for item in validation["incomplete"]))
        self.assertEqual(diagnose_batch(report, manifest)["status"], "inconclusive")

    def test_report_artifact_paths_must_stay_inside_report_and_hash_exact_bytes(self):
        report, manifest = fixture()
        row = report["samples"][0]
        row["stdout_path"] = "../outside.stdout"
        validation = validate_measurement_batch(report, manifest)
        self.assertTrue(any("stdout_path must remain inside" in error for error in validation["errors"]))

        report, manifest = fixture()
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            for sample in report["samples"]:
                for path_field, hash_field, data in (("stdout_path", "stdout_sha256", b"stdout"),
                                                     ("stderr_path", "stderr_sha256", b"stderr")):
                    path = root / Path(*sample[path_field].split("/"))
                    path.parent.mkdir(parents=True, exist_ok=True)
                    path.write_bytes(data)
                    sample[hash_field] = hashlib.sha256(data).hexdigest()
            validation = validate_measurement_batch(report, manifest, root)
        self.assertEqual(validation, {"errors": [], "incomplete": []})

    def test_equal_weight_geometric_mean_and_missing_case_coverage(self):
        report, manifest = fixture()
        for index, category in enumerate(("aggregate", "sort")):
            cid = f"processing-{index}"
            case = {"case_id": cid, "category": category, "size_class": "small"}
            manifest["workload_cases"].append(case)
            report["cases"].append(cid)
            add_case_samples(report, case, [100] * 10,
                             {"native": 1, "baseline": 4 if index == 0 else 9, "candidate": 1})
        result = diagnose_batch(report, manifest)
        self.assertAlmostEqual(result["processing_speedup_geometric_mean"], (3 * 4 * 9) ** (1 / 3))
        report["cases"].remove("processing-1")
        result = diagnose_batch(report, manifest)
        self.assertIn("<case_inventory>", result["incomplete_cases"])
        self.assertIsNone(result["processing_speedup_geometric_mean"])


if __name__ == "__main__":
    unittest.main()
