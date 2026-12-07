import hashlib
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from benchmark_process import ProcessSample
from windows_benchmark import METRIC, freeze, manifest_id, rounds, run_sample, sample_passes, write_json
from windows_evidence import EvidenceError, artifact


class BenchmarkContractTests(unittest.TestCase):
    def test_report_replacement_retries_a_windows_sharing_violation(self):
        with TemporaryDirectory() as temporary:
            report = Path(temporary) / "batch.json"
            report.write_text('{"samples": []}', encoding="utf-8")
            replace = Path.replace
            blocked = PermissionError("reader still holds the report")
            blocked.winerror = 5
            calls = []

            def replace_after_reader_closes(source, destination):
                calls.append(destination)
                if len(calls) == 1:
                    raise blocked
                return replace(source, destination)

            with patch.object(Path, "replace", replace_after_reader_closes):
                write_json(report, {"samples": [1]})

            self.assertEqual(calls, [report, report])
            self.assertEqual(json.loads(report.read_text(encoding="utf-8")), {"samples": [1]})

    def test_manifest_identity_excludes_its_own_hash_but_covers_case_limits(self):
        draft = {"manifest_id": None, "cases": [{"instruction_limit": 20}]}
        expected = manifest_id(draft)
        draft["manifest_id"] = expected
        self.assertEqual(manifest_id(draft), expected)
        draft["cases"][0]["instruction_limit"] += 1
        self.assertNotEqual(manifest_id(draft), expected)

    def test_independent_batches_reverse_each_round_and_rotate_first_role(self):
        roles = ("control", "candidate", "native_jq")
        orders_a = list(rounds(roles, "A", 10))
        orders_b = list(rounds(roles, "B", 10))
        self.assertEqual(orders_a[0], roles)
        for order_a, order_b in zip(orders_a, orders_b, strict=True):
            self.assertEqual(order_b, order_a[::-1])
        for first, second in zip(orders_a[::2], orders_a[1::2], strict=True):
            self.assertEqual(second, first[::-1])
        self.assertEqual({order[0] for order in orders_a[:6]}, set(roles))

    def test_invalid_batch_does_not_default_to_a(self):
        with self.assertRaises(EvidenceError):
            list(rounds(("control",), "C", 1))

    def test_sample_retains_failures_and_raw_output(self):
        with TemporaryDirectory() as temporary:
            report = Path(temporary)
            reference_stdout, reference_stderr = report / "ref.out", report / "ref.err"
            reference_stdout.write_bytes(b"expected")
            reference_stderr.write_bytes(b"")
            reference = {"stdout": artifact(report, reference_stdout),
                         "stderr": artifact(report, reference_stderr),
                         "exit_status": 0, "path_substitutions": []}
            case = {"reference": reference}
            invocation = (report, None, {}, 1, 1000, ["guest"], None)
            situations = (
                ("timeout", 124, b"", b"", None, "timeout"),
                ("completed", 1, b"", b"recarve: instruction limit", None, "instruction_limit"),
                ("completed", 0, b"expected", b"", "query failed", "exited"),
                ("completed", 0, b"wrong", b"", None, "exited"),
            )
            for i, (status, exit_code, out, err, error, expected) in enumerate(situations):
                def fake_run(_command, **kwargs):
                    stdout, stderr = kwargs["stdout_path"], kwargs["stderr_path"]
                    stdout.parent.mkdir(parents=True, exist_ok=True)
                    stdout.write_bytes(out)
                    stderr.write_bytes(err)
                    return ProcessSample(100, exit_code, status, None if error else 10,
                                         METRIC, 10, "bytes", stdout, stderr, error)

                with self.subTest(status=status, error=error), patch("windows_benchmark.run_windows", fake_run):
                    row = run_sample(report, "case", case, invocation, {"control": "exe"},
                                     "control", "measured", 0, i, 1)
                    self.assertEqual(row["execution"], expected)
                    self.assertFalse(sample_passes(row))
                    self.assertEqual((report / row["stdout"]["path"]).read_bytes(), out)
                    self.assertEqual((report / row["stderr"]["path"]).read_bytes(), err)
                    self.assertIsNotNone(row["reason"])

    def test_freeze_rejects_bad_rows_and_tampered_streams(self):
        with TemporaryDirectory() as temporary:
            root = Path(temporary)
            calibration = root / "calibration"
            calibration.mkdir()
            draft = root / "draft.json"
            draft.write_bytes(b"{}")
            output = root / "frozen.json"
            stdout, stderr = calibration / "stdout", calibration / "stderr"
            stdout.write_bytes(b"ok\n")
            stderr.write_bytes(b"")
            captures = {"stdout": artifact(calibration, stdout), "stderr": artifact(calibration, stderr)}
            sample = dict(case_id="work", role="control", execution="exited", correctness="pass",
                          reason=None, duration_ns=100, peak_memory_bytes=200, exit_status=0, **captures)
            row = dict(case_id="work", status="pass", samples=[sample])
            report = dict(schema_version=1, status="pass",
                          draft_sha256=hashlib.sha256(draft.read_bytes()).hexdigest(),
                          host=dict(platform="Windows", architecture="AMD64"),
                          builds=[dict(role="control", source_revision="a" * 40)], cases=[row])
            case = dict(reference=dict(exit_status=0, path_substitutions=[], **captures))
            manifest = dict(baseline_revision="a" * 40)
            args = SimpleNamespace(manifest=draft, calibration=calibration, output=output)
            raw = calibration / "calibration.json"
            with patch("windows_benchmark.load_manifest", return_value=(manifest, {"work": case})):
                for rows in ([], [row, row], [{**row, "status": "failed"}]):
                    with self.subTest(rows=rows), self.assertRaises(EvidenceError):
                        raw.write_text(json.dumps({**report, "cases": rows}), encoding="utf-8")
                        freeze(args)
                raw.write_text(json.dumps(report), encoding="utf-8")
                stdout.write_bytes(b"tampered")
                with self.assertRaisesRegex(EvidenceError, "digest or size mismatch"):
                    freeze(args)
                stdout.write_bytes(b"ok\n")
                self.assertEqual(freeze(args), 0)
            frozen = json.loads(output.read_bytes())
            self.assertEqual(frozen["manifest_id"], manifest_id(frozen))
            self.assertTrue(all((root / entry["path"]).is_file() for entry in frozen["calibration_evidence"]))
