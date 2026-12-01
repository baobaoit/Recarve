import math
import unittest

from jq_benchmark_stats import diagnose_batch


def fixture(durations=(100, 200, 300, 400, 500, 600, 700, 800, 900, 1000)):
    cases = [{"case_id": "filter-small", "category": "filter", "size_class": "small"}]
    manifest = {"manifest_id": "m1", "workload_cases": cases, "sample_policy": {"measured": 10}}
    report = {"manifest_id": "m1", "batch_id": "A", "collection_status": "passed", "cases": ["filter-small"], "samples": []}
    for role, factor in (("native", 2), ("baseline", 3), ("candidate", 1)):
        for i, duration in enumerate(durations):
            report["samples"].append({"sample_id": f"{role}-{i}", "case_id": "filter-small", "role": role,
                "phase": "measured", "round_index": i, "duration_ns": duration * factor, "execution_status": "completed",
                "correctness": "passed", "peak_memory_bytes": (100 if role == "baseline" else 120 if role == "candidate" else 90),
                "memory_metric": "peak resident bytes"})
    return report, manifest


class BenchmarkStatsTests(unittest.TestCase):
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

    def test_missing_and_failed_samples_are_visible(self):
        report, manifest = fixture()
        row = next(s for s in report["samples"] if s["role"] == "candidate" and s["sample_id"] == "candidate-0")
        row["execution_status"] = "timeout"
        report["samples"] = [s for s in report["samples"] if not (s["role"] == "baseline" and s["sample_id"] == "baseline-0")]
        result = diagnose_batch(report, manifest)
        case = result["cases"]["filter-small"]
        self.assertEqual(case["status"], "failed")
        self.assertEqual(case["roles"]["candidate"]["failed_samples"][0]["execution_status"], "timeout")
        self.assertEqual(case["roles"]["baseline"]["coverage"], "incomplete")
        self.assertIn("filter-small", result["failed_cases"])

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
        candidate = [s for s in report["samples"] if s["role"] == "candidate"]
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
        report["samples"].append({"sample_id": "candidate-0", "case_id": "filter-small", "role": "candidate",
                                  "phase": "warmup", "execution_status": "completed", "correctness": "passed"})
        report["cases"] = [{"unexpected": "unhashable inventory entry"}]
        result = diagnose_batch(report, manifest)
        self.assertEqual(result["duplicate_sample_ids"], ["candidate-0"])
        self.assertEqual(result["cases"]["filter-small"]["roles"]["candidate"]["coverage"], "incomplete")
        self.assertIn("<case_inventory>", result["incomplete_cases"])

    def test_equal_weight_geometric_mean_and_missing_case_coverage(self):
        report, manifest = fixture()
        for index, category in enumerate(("aggregate", "sort")):
            cid = f"processing-{index}"
            manifest["workload_cases"].append({"case_id": cid, "category": category, "size_class": "small"})
            report["cases"].append(cid)
            for role, factor in (("native", 1), ("baseline", 4 if index == 0 else 9), ("candidate", 1)):
                for i in range(10):
                    report["samples"].append({"sample_id": f"{cid}-{role}-{i}", "case_id": cid, "role": role,
                        "phase": "measured", "round_index": i, "duration_ns": factor * 100, "execution_status": "completed",
                        "correctness": "passed", "peak_memory_bytes": 100, "memory_metric": "m"})
        result = diagnose_batch(report, manifest)
        self.assertAlmostEqual(result["processing_speedup_geometric_mean"], (3 * 4 * 9) ** (1 / 3))
        report["cases"].remove("processing-1")
        result = diagnose_batch(report, manifest)
        self.assertIn("<case_inventory>", result["incomplete_cases"])
        self.assertIsNone(result["processing_speedup_geometric_mean"])


if __name__ == "__main__":
    unittest.main()
