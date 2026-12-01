import hashlib
import json
from pathlib import Path
import tempfile
import unittest
from argparse import Namespace
from types import SimpleNamespace
from unittest.mock import patch

import jq_filter_probe as probe


class FilterProbeTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.report = self.root / "report"
        self.native = self.root / "jq"
        self.baseline = self.root / "recarve"
        self.guest = self.root / "guest"
        for path in (self.native, self.baseline, self.guest):
            path.write_bytes(b"fixture")
        self.manifest = {
            "state": "draft", "jq_version": "1.8.1", "jq_source_commit": "0" * 40,
            "generator_sha256": "x", "environment_allowlist": {"LC_ALL": "C"},
            "toolchain_selection": {"rust": "1.90.0"},
            "sample_policy": {"initial": 1, "warmup": 3, "measured": 10},
            "asset_records": {"linux-native": {"sha256": "a"}, "guest": {"sha256": "b"}},
            "baseline_runtime": {"lockfile_sha256": "c"},
            "workload_cases": [{"case_id": "filter-large", "generator": {"record_count": 10000},
                                "input_mode": "stdin", "input_path": "filter-large.jsonl",
                                "jq_args": ["-c", "."], "native_windows_args": ["--binary"],
                                "timeout_seconds": 180, "expected_exit_status": 0}],
        }
        self.args = Namespace(manifest=self.root / "draft.json", native=self.native,
                              baseline=self.baseline, guest=self.guest, report=self.report)
        self.report_bytes = b"input\n"
        self.report_sha = hashlib.sha256(self.report_bytes).hexdigest()

    def tearDown(self):
        self.temp.cleanup()

    def mocked_run(self, outcomes):
        def execute(command, cwd, env, input_file, stdout, stderr, timeout):
            role = "baseline" if "run" in command else "native"
            status, exit_status, out, err = outcomes[role].pop(0)
            stdout.parent.mkdir(parents=True, exist_ok=True)
            stdout.write_bytes(out)
            stderr.write_bytes(err)
            return {"duration_ns": 750_000_000, "exit_status": exit_status,
                    "execution_status": status, "peak_memory_bytes": 1024,
                    "memory_metric": "test", "error": None}
        return execute

    def run_case(self, outcomes):
        fake_generator = type("Generator", (), {
            "build_record": staticmethod(lambda i, seed: {"value": i, "values": [], "text": f"record-{i:08d}"}),
            "canonical_bytes": staticmethod(lambda value: json.dumps(value, sort_keys=True, separators=(",", ":")).encode()),
        })
        identity = {"role": "test", "executable_sha256": "d"}
        with patch.object(probe.bench, "_load_manifest", return_value=self.manifest), \
             patch.object(probe.bench, "_sha", side_effect=lambda p: "x" if str(p).endswith("generate_inputs.py") else "b"), \
             patch.object(probe.importlib.util, "spec_from_file_location", return_value=SimpleNamespace(loader=SimpleNamespace(exec_module=lambda module: None))), \
             patch.object(probe.importlib.util, "module_from_spec", return_value=fake_generator), \
             patch.object(probe.bench, "host_identity", return_value={"platform": "Linux"}), \
             patch.object(probe.bench, "executable_identity", return_value=identity), \
             patch.object(probe.bench, "read_build_metadata", return_value={"binary_sha256": "b", "lockfile_sha256": "c", "source_sha": "0" * 40, "rustc_version": "rustc 1.90.0"}), \
             patch.object(probe.bench, "validate_baseline_identity"), \
             patch.object(probe.bench, "_build_role_identity", return_value=identity), \
             patch.object(probe.bench, "comparison_environment", return_value={}), \
             patch.object(probe.bench, "_execute", side_effect=self.mocked_run(outcomes)):
            with patch.object(probe, "RECORD_COUNT", 1), \
                 patch.object(probe, "EXPECTED_BYTES", len(b'{"text":"record-00000000","value":0,"values":[0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0]}\n')), \
                 patch.object(probe, "EXPECTED_SHA256", hashlib.sha256(b'{"text":"record-00000000","value":0,"values":[0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0]}\n').hexdigest()), \
                 patch.object(probe, "INSTRUCTION_LIMIT", 50_000_000_000):
                return probe.run_probe(self.args)

    def test_completed_matching_runs_exit_zero_and_record_median(self):
        native = [("completed", 0, b"ok\n", b"") for _ in range(3)]
        baseline = [("completed", 0, b"ok\n", b"")]
        self.assertEqual(self.run_case({"native": native, "baseline": baseline}), 0)
        report = json.loads((self.report / "filter-probe.json").read_text())
        self.assertEqual(report["kind"], "filter-probe")
        self.assertTrue(report["native_median_under_1s"])
        self.assertTrue(report["comparisons"]["native_vs_baseline_byte_exact_match"])
        self.assertEqual(report["projected_filter_batch_seconds"], 31.5)

    def test_timeout_fails_and_is_classified(self):
        native = [("timeout", None, b"partial", b"") for _ in range(3)]
        baseline = [("completed", 0, b"ok\n", b"")]
        self.assertEqual(self.run_case({"native": native, "baseline": baseline}), 1)
        report = json.loads((self.report / "filter-probe.json").read_text())
        self.assertEqual(report["native_runs"][0]["failure_classification"], "timeout")
        self.assertEqual(report["status"], "failed")
        self.assertIsNone(report["projected_filter_batch_seconds"])

    def test_output_mismatch_fails(self):
        native = [("completed", 0, b"ok\n", b"") for _ in range(3)]
        baseline = [("completed", 0, b"different\n", b"")]
        self.assertEqual(self.run_case({"native": native, "baseline": baseline}), 1)
        report = json.loads((self.report / "filter-probe.json").read_text())
        self.assertFalse(report["comparisons"]["native_vs_baseline_stdout_byte_exact"])


if __name__ == "__main__":
    unittest.main()
