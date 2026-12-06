import unittest

from windows_benchmark_summary import evaluate, repeatable_improvement, unstable


class BenchmarkGateTests(unittest.TestCase):
    def test_improvement_must_strictly_exceed_larger_batch_drift_twice(self):
        self.assertFalse(repeatable_improvement((100, 110), (90, 95)))
        self.assertTrue(repeatable_improvement((100, 110), (89, 95)))
        self.assertFalse(repeatable_improvement((100, 110), (95, 90)))

    def test_exact_ten_percent_drift_is_stable(self):
        self.assertFalse(unstable((100, 110)))
        self.assertTrue(unstable((100, 111)))
        self.assertTrue(unstable((111, 100)))

    def test_one_case_over_memory_limit_fails_a_complete_pair(self):
        manifest = {"sample_policy": {"samples_per_role": 10}}
        cases = {"heap": {"category": "allocation", "work": {"units": 128}}}
        batch = {"kind": "isolated", "status": "complete"}
        observations = {("heap", "control"): [(100, 100)] * 10,
                        ("heap", "candidate"): [(90, 121)] * 10}
        statuses, results, _, _ = evaluate(
            manifest, cases, [batch, batch], [(0, {}, observations), (0, {}, observations)]
        )
        self.assertEqual(statuses, {"failed"})
        self.assertTrue(all(row["status"] == "failed" for row in results if row["role"] == "candidate"))

    def test_missing_observations_are_incomplete(self):
        manifest = {"sample_policy": {"samples_per_role": 10}}
        cases = {"startup": {"category": "startup", "work": None}}
        batch = {"kind": "baseline", "status": "complete"}
        statuses, results, _, _ = evaluate(manifest, cases, [batch, batch], [(10, {}, {}), (10, {}, {})])
        self.assertEqual(statuses, {"incomplete"})
        self.assertTrue(all(row["median_duration_ns"] is None for row in results))
