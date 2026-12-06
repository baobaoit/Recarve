from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from windows_benchmark import BOUNDARY, METRIC
from windows_benchmark_summary import batch_validate, evaluate, repeatable_improvement, unstable
from windows_evidence import artifact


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

    def test_baseline_reports_startup_delta_and_processing_slowdown(self):
        manifest = {"sample_policy": {"samples_per_role": 10}}
        cases = {"version": {"category": "startup", "native_jq_args": []},
                 "filter": {"category": "processing", "native_jq_args": [],
                            "work": {"units": 100}}}
        batch = {"kind": "baseline", "status": "complete"}
        observations = {(case_id, role): [(duration, 200)] * 10
                        for case_id in cases
                        for role, duration in (("control", 120), ("native_jq", 40))}
        statuses, results, comparisons, wins = evaluate(
            manifest, cases, [batch, batch], [(0, {}, observations)] * 2)

        self.assertEqual(statuses, set())
        self.assertEqual(wins, set())
        self.assertEqual(comparisons[0]["startup_added_ns_vs_native"], 80)
        self.assertEqual(comparisons[2]["processing_slowdown_vs_native"], 3)
        self.assertEqual(results[2]["throughput_per_second"], 100 * 1e9 / 120)

    def test_complete_paired_results_distinguish_regression_and_target_wins(self):
        manifest = {"sample_policy": {"samples_per_role": 10}}
        cases = {key: {"category": "allocation"} for key in ("selected", "other", "regression")}
        batch = {"kind": "isolated", "status": "complete"}
        samples = {"selected": 100, "other": 90, "regression": 111}
        observations = {(case, role): [(duration, 100)] * 10
                        for case, candidate in samples.items()
                        for role, duration in (("control", 100), ("candidate", candidate))}
        statuses, results, _, wins = evaluate(
            manifest, cases, [batch, batch], [(0, {}, observations)] * 2)

        self.assertEqual(statuses, {"failed"})
        self.assertEqual(wins, {"other"})
        self.assertFalse(wins.intersection({"selected"}))
        self.assertEqual([row["case_id"] for row in results if row["status"] == "failed"],
                         ["regression", "regression"])

    def test_capture_validation_accepts_the_expected_nonzero_exit_and_excludes_unusable_timing(self):
        revision = "a" * 40
        manifest = {"manifest_id": "b" * 64, "baseline_revision": revision,
                    "sample_policy": {"warmups_per_role": 3, "samples_per_role": 10}}
        with TemporaryDirectory() as temporary:
            folder = Path(temporary)
            stdout, stderr = folder / "stdout", folder / "stderr"
            stdout.write_bytes(b"")
            stderr.write_bytes(b"expected error")
            captures = {channel: artifact(folder, path)
                        for channel, path in (("stdout", stdout), ("stderr", stderr))}
            sample = dict(case_id="resize", role="control", execution="exited", correctness="pass",
                          duration_ns=100, peak_memory_bytes=1000, exit_status=7, **captures)
            rows = [dict(sample, phase=phase, round=index, sequence=sequence)
                    for sequence, (phase, index) in enumerate(
                        (phase, index)
                        for phase, count in (("initial", 1), ("warmup", 3), ("measured", 10))
                        for index in range(count))]
            cases = {"resize": {"category": "allocation", "reference":
                               dict(captures, exit_status=7, path_substitutions=[])}}
            batch = dict(schema_version=1, manifest_id=manifest["manifest_id"], batch="A",
                         memory_metric=METRIC, timing_boundary=BOUNDARY, kind="baseline",
                         status="complete", builds=[{"role": "control", "source_revision": revision}],
                         host={"platform": "Windows", "architecture": "AMD64",
                               "clock_resolution_ns": 10}, samples=rows)

            checked = batch_validate(folder, batch, "A", manifest, cases)
            self.assertEqual(len(checked[2]["resize", "control"]), 10)
            self.assertFalse(checked[1])

            rows[-1]["duration_ns"] = 10
            checked = batch_validate(folder, batch, "A", manifest, cases)
            statuses, results, _, _ = evaluate(manifest, cases, [batch, batch], [checked] * 2)
            self.assertEqual(statuses, {"incomplete"})
            self.assertIn("clock resolution", results[0]["reasons"][0])
