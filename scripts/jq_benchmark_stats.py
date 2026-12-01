"""Pure statistical diagnostics for one jq benchmark batch."""

from __future__ import annotations

import math
import statistics
from collections import defaultdict
from typing import Any

ROLES = ("native", "baseline", "candidate")
PROCESSING = {"filter", "aggregate", "sort", "string", "regex", "stream"}


def _median(values: list[int]) -> float | int:
    return statistics.median(values)


def _p95(values: list[int]) -> int:
    ordered = sorted(values)
    return ordered[math.ceil(0.95 * len(ordered)) - 1]


def diagnose_batch(report: dict[str, Any], manifest: dict[str, Any]) -> dict[str, Any]:
    """Summarize measured samples in a collector report against its frozen manifest.

    Returns raw, unrounded numbers. A known failed sample marks its case failed;
    absent, malformed, or incompatible evidence is reported as inconclusive.
    """
    cases = manifest.get("workload_cases")
    if not isinstance(cases, list):
        raise ValueError("manifest workload_cases must be an array")
    by_id = {c.get("case_id"): c for c in cases if isinstance(c, dict) and isinstance(c.get("case_id"), str)}
    expected = set(by_id)
    report_cases = report.get("cases")
    inventory_is_string_list = isinstance(report_cases, list) and all(isinstance(x, str) for x in report_cases)
    expected_report_cases = set(report_cases) if inventory_is_string_list else set()
    duplicate_report_cases = sorted({x for x in report_cases if isinstance(x, str) and report_cases.count(x) > 1}) if isinstance(report_cases, list) else []
    samples = report.get("samples") if isinstance(report.get("samples"), list) else []
    grouped: dict[tuple[str, str], list[dict[str, Any]]] = defaultdict(list)
    duplicate_ids: set[str] = set()
    seen_ids: set[str] = set()
    duplicate_rounds: set[tuple[str, str, Any]] = set()
    seen_rounds: set[tuple[str, str, Any]] = set()
    for sample in samples:
        if isinstance(sample, dict):
            sid = sample.get("sample_id")
            if isinstance(sid, str):
                if sid in seen_ids:
                    duplicate_ids.add(sid)
                seen_ids.add(sid)
        if isinstance(sample, dict) and sample.get("phase") == "measured" and sample.get("case_id") in expected and sample.get("role") in ROLES:
            grouped[(sample["case_id"], sample["role"])].append(sample)
            round_index = sample.get("round_index")
            # A round index must be a hashable integer to participate in round checks.
            if isinstance(round_index, int) and not isinstance(round_index, bool):
                round_key = (sample["case_id"], sample["role"], round_index)
                if round_key in seen_rounds:
                    duplicate_rounds.add(round_key)
                seen_rounds.add(round_key)

    result_cases: dict[str, Any] = {}
    failed_cases: list[str] = []
    incomplete: list[str] = []
    for case_id, case in by_id.items():
        roles: dict[str, Any] = {}
        case_failed = False
        case_incomplete = False
        for role in ROLES:
            rows = grouped[(case_id, role)]
            valid: list[dict[str, Any]] = []
            failure_rows: list[dict[str, Any]] = []
            for row in rows:
                status = row.get("execution_status")
                if status != "completed" or row.get("correctness") != "passed":
                    failure_rows.append(row)
                    continue
                duration = row.get("duration_ns")
                if isinstance(duration, int) and not isinstance(duration, bool) and duration > 0:
                    valid.append(row)
                else:
                    failure_rows.append({**row, "diagnostic_error": "duration_ns must be a positive integer"})
            expected_count = manifest.get("sample_policy", {}).get("measured")
            dup_rows = [r for r in rows if r.get("sample_id") in duplicate_ids or
                        (isinstance(r.get("round_index"), int) and not isinstance(r.get("round_index"), bool)
                         and (case_id, role, r.get("round_index")) in duplicate_rounds)]
            coverage_ok = (isinstance(expected_count, int) and not isinstance(expected_count, bool)
                           and len(rows) == expected_count and len(valid) == expected_count
                           and not dup_rows and {r.get("round_index") for r in rows} == set(range(expected_count)))
            if failure_rows:
                case_failed = True
            if not coverage_ok:
                case_incomplete = True
            entry: dict[str, Any] = {
                "coverage": "complete" if coverage_ok else "incomplete",
                "expected_samples": expected_count,
                "observed_samples": len(rows),
                "valid_samples": len(valid),
                "duplicate_sample_ids": sorted({r.get("sample_id") for r in dup_rows if r.get("sample_id") in duplicate_ids}),
                "duplicate_round_indices": sorted({r.get("round_index") for r in dup_rows if (case_id, role, r.get("round_index")) in duplicate_rounds}, key=str),
                "failed_samples": [
                    {"sample_id": row.get("sample_id"), "execution_status": row.get("execution_status"),
                     "correctness": row.get("correctness"), "error": row.get("diagnostic_error", row.get("error") or row.get("error_details"))}
                    for row in failure_rows
                ],
            }
            if valid:
                durations = [row["duration_ns"] for row in valid]
                entry.update({"median_ns": _median(durations), "p95_ns": _p95(durations)})
                peaks = [row.get("peak_memory_bytes") for row in valid]
                if all(isinstance(p, int) and not isinstance(p, bool) and p > 0 for p in peaks):
                    metrics = {row.get("memory_metric") for row in valid}
                    entry["maximum_peak_memory_bytes"] = max(peaks)
                    entry["memory_metric"] = next(iter(metrics)) if len(metrics) == 1 else None
                    if len(metrics) != 1 or None in metrics or "" in metrics:
                        entry["memory_error"] = "measured samples have missing or inconsistent memory metrics"
                else:
                    entry["memory_error"] = "one or more measured samples lack a positive peak_memory_bytes"
            else:
                entry["median_ns"] = None
                entry["p95_ns"] = None
            roles[role] = entry
        ratios: dict[str, Any] = {}
        for label, numerator, denominator in (("speedup", "baseline", "candidate"),
                                               ("candidate_baseline_time_ratio", "candidate", "baseline"),
                                               ("candidate_native_slowdown", "candidate", "native")):
            a, b = roles[numerator]["median_ns"], roles[denominator]["median_ns"]
            ratios[label] = a / b if a is not None and b is not None and b > 0 else None
            if a is not None and (b is None or b <= 0):
                ratios[label + "_error"] = "invalid or missing denominator"
        base, cand = roles["baseline"], roles["candidate"]
        base_metric, cand_metric = base.get("memory_metric"), cand.get("memory_metric")
        base_peak, cand_peak = base.get("maximum_peak_memory_bytes"), cand.get("maximum_peak_memory_bytes")
        ratios["candidate_baseline_memory_ratio"] = (
            cand_peak / base_peak if base_peak and cand_peak and base_metric == cand_metric else None
        )
        if not base_peak or not cand_peak or not base_metric or not cand_metric or base_metric != cand_metric:
            ratios["candidate_baseline_memory_ratio_error"] = "invalid denominator, missing peak, or mismatched metric kind"
            if case.get("size_class") == "large":
                case_incomplete = True
        if case.get("size_class") == "large" and (base.get("memory_error") or cand.get("memory_error")):
            case_incomplete = True
        result_cases[case_id] = {"category": case.get("category"), "size_class": case.get("size_class"),
                                 "roles": roles, "ratios": ratios,
                                 "status": "failed" if case_failed else "inconclusive" if case_incomplete else "passed"}
        if case_failed:
            failed_cases.append(case_id)
        elif case_incomplete:
            incomplete.append(case_id)

    processing_ids = [cid for cid, case in by_id.items() if case.get("category") in PROCESSING]
    gm_values: list[float] = []
    gm_missing: list[str] = []
    for cid in processing_ids:
        ratio = result_cases[cid]["ratios"]["speedup"]
        if ratio is None or ratio <= 0:
            gm_missing.append(cid)
        else:
            gm_values.append(ratio)
    inventory_complete = inventory_is_string_list and expected_report_cases == expected and not duplicate_report_cases
    processing_complete = all(result_cases[cid]["status"] == "passed" for cid in processing_ids)
    gm = math.exp(sum(math.log(value) for value in gm_values) / len(processing_ids)) if processing_ids and inventory_complete and processing_complete and report.get("collection_status") == "passed" and not gm_missing and len(gm_values) == len(processing_ids) else None
    if report.get("manifest_id") != manifest.get("manifest_id"):
        incomplete.append("<manifest_identity>")
    if not inventory_complete:
        incomplete.append("<case_inventory>")
    if duplicate_report_cases:
        incomplete.append("<duplicate_case_inventory>")
    if report.get("collection_status") != "passed":
        incomplete.append("<collection_status>")
    status = "failed" if failed_cases else "inconclusive" if incomplete else "passed"
    return {"batch_id": report.get("batch_id"), "manifest_id": manifest.get("manifest_id"),
            "status": status, "failed_cases": failed_cases, "incomplete_cases": list(dict.fromkeys(incomplete)),
            "cases": result_cases,
            "processing_speedup_geometric_mean": gm,
            "processing_speedup_coverage": {"expected_cases": len(processing_ids), "included_cases": len(gm_values), "missing_cases": gm_missing},
            "duplicate_sample_ids": sorted(duplicate_ids),
            "duplicate_measured_rounds": [{"case_id": c, "role": r, "round_index": n} for c, r, n in sorted(duplicate_rounds, key=str)],
            "duplicate_report_cases": duplicate_report_cases}
