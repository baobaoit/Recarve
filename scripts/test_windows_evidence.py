import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from windows_evidence import EvidenceError, artifact, freeze_targets, verify_targets, verify_trial


class DiagnosticEvidenceTests(unittest.TestCase):
    def setUp(self):
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.revision = "a" * 40
        self.manifest = {"manifest_id": "b" * 64, "baseline_revision": self.revision,
                         "cases": [{"id": "filter", "category": "processing"},
                                   {"id": "alloc", "category": "allocation"},
                                   {"id": "compute", "category": "compute"}]}

    def capture(self, case, number, operations, *, revision=None):
        records = []
        for operation, parent, inclusive, exclusive in operations:
            for mode, duration in (("inclusive", inclusive), ("exclusive", exclusive)):
                records.append(dict(case_id=case, runtime_revision=revision or self.revision,
                                    operation=operation, scope="allocation", call_count=1,
                                    parent_operation=parent, timing_mode=mode,
                                    total_duration_ns=duration))
        path = self.root / f"{case}-{number}.json"
        path.write_text(json.dumps(dict(schema_version=1, case_id=case,
                                        runtime_revision=revision or self.revision,
                                        measurement_overhead_ns=10, operations=records)),
                        encoding="utf-8")
        return artifact(self.root, path)

    def test_ranks_exclusive_costs_and_ties_and_keeps_case_links(self):
        captures = [
            self.capture("filter", 1, [("parent", None, 120, 20), ("inner", "parent", 100, 100)]),
            self.capture("alloc", 1, [("sweep", None, 110, 110), ("elsewhere", None, 100, 100),
                                      ("unranked", None, 1, 1)]),
        ]
        result = freeze_targets(self.root, self.manifest, captures, "2026-01-01T00:00:00Z")
        self.assertEqual([(row["rank"], row["operation"], row["case_id"]) for row in result["targets"]],
                         [(1, "sweep", "alloc"), (2, "elsewhere", "alloc"), (3, "inner", "filter")])
        self.assertEqual(verify_targets(self.root, self.manifest, result), {"alloc", "filter"})
        result["targets"].pop()
        with self.assertRaisesRegex(EvidenceError, "target ranking"):
            verify_targets(self.root, self.manifest, result)

    def test_rejects_double_counted_nested_time_and_wrong_revision(self):
        invalid = [
            self.capture("filter", 1, [("outer", None, 20, 15), ("nested", "outer", 10, 10)]),
            self.capture("filter", 2, [("outer", None, 20, 20)], revision="c" * 40),
        ]
        allocation = self.capture("alloc", 1, [("allocate", None, 10, 10)])
        for record in invalid:
            with self.subTest(record=record["path"]), self.assertRaises(EvidenceError):
                freeze_targets(self.root, self.manifest, [record, allocation], "2026-01-01T00:00:00Z")

    def test_rejects_duplicate_capture_and_manifest_mismatch(self):
        allocation = self.capture("alloc", 1, [("allocate", None, 10, 10)])
        filtering = self.capture("filter", 1, [("read", None, 10, 10)])
        with self.assertRaisesRegex(EvidenceError, "duplicate"):
            freeze_targets(self.root, self.manifest, [allocation, filtering, filtering], "2026-01-01T00:00:00Z")
        frozen = freeze_targets(self.root, self.manifest, [allocation, filtering], "2026-01-01T00:00:00Z")
        with self.assertRaisesRegex(EvidenceError, "manifest"):
            verify_targets(self.root, dict(self.manifest, manifest_id="c" * 64), frozen)

    def test_rejects_acceptance_captures_as_diagnostic_evidence(self):
        path = self.root / "batch.json"
        path.write_text('{"schema_version": 1, "kind": "baseline", "samples": []}', encoding="utf-8")
        with self.assertRaises(EvidenceError):
            freeze_targets(self.root, self.manifest, [artifact(self.root, path)], "2026-01-01T00:00:00Z")

    def test_deferral_without_candidate_and_adoption_requirements(self):
        trial = dict(id="bounded-heap", kind="memory", control_revision=self.revision,
                     candidate_revision=None, target_case_ids=["alloc"], hypothesis="Bound peak commit",
                     decision="defer", reason="Ownership invariant unresolved",
                     diagnostic_artifacts=[], comparison_artifact=None)
        self.assertEqual(verify_trial(self.root, trial, {"alloc"}), [])
        with self.assertRaisesRegex(EvidenceError, "adoption requires"):
            verify_trial(self.root, dict(trial, decision="adopt"), {"alloc"})
        with self.assertRaisesRegex(EvidenceError, "target cases"):
            verify_trial(self.root, trial, {"filter"})
