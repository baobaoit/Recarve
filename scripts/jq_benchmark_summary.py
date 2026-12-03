"""Acceptance evaluator for paired jq benchmark reports."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any, Callable

from jq_benchmark_stats import diagnose_batch, summarize_startup, validate_batch_pair

HOSTS = {"Linux": "linux", "Windows": "windows", "Darwin": "intel-macos"}


def _read_json(path: Path) -> dict[str, Any]:
    value = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(value, dict):
        raise ValueError(f"{path} must contain a JSON object")
    return value


def summarize(manifest_path: Path, report_paths: list[Path], compatibility_path: Path,
              output: Path, compatibility_validator: Callable[..., dict[str, Any]] | None = None) -> int:
    """Write comparison.json and summary.md. Return contract exit code."""
    manifest = _read_json(manifest_path)
    manifest_digest = hashlib.sha256(manifest_path.read_bytes()).hexdigest()
    canonical = dict(manifest)
    recorded_manifest_id = canonical.pop("manifest_id", None)
    calculated_manifest_id = hashlib.sha256(json.dumps(canonical, sort_keys=True, separators=(",", ":"),
                                               ensure_ascii=False).encode("utf-8")).hexdigest()
    if manifest.get("state") != "frozen" or recorded_manifest_id != calculated_manifest_id:
        raise ValueError("manifest must be frozen and have a valid canonical manifest_id")
    reports: list[tuple[Path, dict[str, Any]]] = []
    report_load_errors: list[str] = []
    for path in report_paths:
        report_file = path / "results.json" if path.is_dir() else path
        try:
            reports.append((report_file.parent, _read_json(report_file)))
        except (OSError, json.JSONDecodeError, ValueError) as error:
            report_load_errors.append(f"{report_file}: {error}")

    grouped: dict[str, dict[str, tuple[Path, dict[str, Any]]]] = {}
    invalid: list[str] = report_load_errors[:]
    candidate_revisions: set[str] = set()
    for directory, report in reports:
        if report.get("manifest_sha256") != manifest_digest:
            invalid.append(f"{directory}: manifest_sha256 does not match the supplied manifest file")
        identities = report.get("executable_identities")
        for identity in identities if isinstance(identities, list) else ():
            if isinstance(identity, dict) and identity.get("role") == "candidate":
                revision = identity.get("full_source_sha")
                if isinstance(revision, str):
                    candidate_revisions.add(revision)
        platform = report.get("host", {}).get("platform") if isinstance(report.get("host"), dict) else None
        host = HOSTS.get(platform) if isinstance(platform, str) else None
        batch = report.get("batch_id")
        if host is None or batch not in ("A", "B"):
            invalid.append(f"{directory}: unknown host platform or batch id")
            continue
        if batch in grouped.setdefault(host, {}):
            invalid.append(f"{host}: duplicate batch {batch}")
        else:
            grouped[host][batch] = (directory, report)
    if len(candidate_revisions) > 1:
        invalid.append("candidate source revision differs across reports")
    for host in HOSTS.values():
        if set(grouped.get(host, {})) != {"A", "B"}:
            invalid.append(f"{host}: exactly one A and one B report are required")

    hosts_result: dict[str, Any] = {}
    all_case_failures: list[str] = []
    all_incomplete: list[str] = invalid[:]
    for host, batches in grouped.items():
        # Diagnose every available report first so a known regression in a lone
        # batch remains visible when its pair is absent.
        pair = None
        if set(batches) == {"A", "B"}:
            (dir_a, a), (dir_b, b) = batches["A"], batches["B"]
            pair = validate_batch_pair(a, b, manifest, dir_a, dir_b)
            lone_diagnostics = pair["batches"]
        else:
            lone_diagnostics = {name: diagnose_batch(report, manifest, directory)
                                for name, (directory, report) in batches.items()}
        for name, diagnostic in lone_diagnostics.items():
            all_case_failures.extend(f"{host}/{name}/{case_id}" for case_id in diagnostic.get("failed_cases", []))
            gm = diagnostic.get("processing_speedup_geometric_mean")
            if gm is not None and gm < 2.0:
                all_case_failures.append(f"{host}/{name}: processing speedup geometric mean {gm:.12g} is below 2.0")
            for cid, case_result in diagnostic.get("cases", {}).items():
                if case_result.get("status") != "passed":
                    continue
                ratios = case_result.get("ratios", {})
                if ratios.get("candidate_baseline_time_ratio") is not None and ratios["candidate_baseline_time_ratio"] > 1.10:
                    all_case_failures.append(f"{host}/{name}/{cid}: candidate time regression exceeds 10%")
                if case_result.get("size_class") == "large" and ratios.get("candidate_baseline_memory_ratio") is not None and ratios["candidate_baseline_memory_ratio"] > 1.20:
                    all_case_failures.append(f"{host}/{name}/{cid}: candidate memory regression exceeds 20%")
        if pair is None:
            has_failed = any(d.get("status") == "failed" for d in lone_diagnostics.values()) or any(reason.startswith(f"{host}/") for reason in all_case_failures)
            hosts_result[host] = {"status": "failed" if has_failed else "inconclusive",
                                  "available_batches": lone_diagnostics}
            continue
        by_batch = lone_diagnostics
        stability_usable = (not pair["errors"] and all(result["status"] == "passed" for result in by_batch.values()))
        if not stability_usable:
            pair["stability"] = {case_id: {role: {"median_a_ns": None, "median_b_ns": None,
                                                       "drift": None, "status": "inconclusive"}
                                                for role in ("native", "baseline", "candidate")}
                                 for case_id in pair.get("stability", {})}
        startup = {name: summarize_startup(rep, manifest) for name, (_, rep) in batches.items()}
        batch_gates: dict[str, Any] = {}
        pair_failed = bool(pair["failed_cases"])
        pair_incomplete = pair["status"] == "inconclusive"
        for name, diag in by_batch.items():
            gm = diag.get("processing_speedup_geometric_mean")
            speedup_pass = gm is not None and gm >= 2.0
            if gm is not None and not speedup_pass:
                pair_failed = True
                all_case_failures.append(f"{host}/{name}: processing speedup geometric mean {gm:.12g} is below 2.0")
            elif gm is None:
                pair_incomplete = True
            gates: dict[str, Any] = {"processing_speedup_geometric_mean": gm,
                                     "processing_speedup_gate": "passed" if speedup_pass else "failed" if gm is not None else "inconclusive",
                                     "cases": {}}
            for case in manifest.get("workload_cases", []):
                if not isinstance(case, dict) or not isinstance(case.get("case_id"), str):
                    continue
                cid = case["case_id"]
                cdata = diag.get("cases", {}).get(cid)
                if not isinstance(cdata, dict):
                    gates["cases"][cid] = {"status": "inconclusive", "reason": "case evidence missing"}
                    pair_incomplete = True
                    continue
                if cdata.get("status") == "failed":
                    pair_failed = True
                    all_case_failures.append(f"{host}/{name}/{cid}: known correctness or execution failure")
                if cdata.get("status") != "passed":
                    gates["cases"][cid] = {"status": cdata.get("status", "inconclusive"),
                                           "reason": "sample evidence is incomplete or contains a known failure",
                                           "diagnostic": cdata}
                    pair_incomplete |= cdata.get("status") != "failed"
                    continue
                ratio = cdata.get("ratios", {}).get("candidate_baseline_time_ratio")
                mem = cdata.get("ratios", {}).get("candidate_baseline_memory_ratio")
                time_state = "passed" if ratio is not None and ratio <= 1.10 else "failed" if ratio is not None else "inconclusive"
                large = case.get("size_class") == "large"
                memory_state = ("passed" if mem is not None and mem <= 1.20 else "failed" if mem is not None else "inconclusive") if large else "not_required"
                status = "failed" if cdata.get("status") == "failed" or time_state == "failed" or memory_state == "failed" else "inconclusive" if cdata.get("status") != "passed" or time_state == "inconclusive" or memory_state == "inconclusive" else "passed"
                gates["cases"][cid] = {"status": status, "candidate_baseline_time_ratio": ratio,
                                       "time_gate": time_state, "candidate_baseline_memory_ratio": mem,
                                       "memory_gate": memory_state, "diagnostic": cdata}
                if status == "failed":
                    pair_failed = True
                    all_case_failures.append(f"{host}/{name}/{cid}")
                elif status == "inconclusive":
                    pair_incomplete = True
            batch_gates[name] = gates
        for name, result in startup.items():
            if result["status"] == "failed":
                pair_failed = True
                all_case_failures.extend(f"{host}/{name}/{cid}" for cid in result["failed_cases"])
            elif result["status"] != "passed":
                pair_incomplete = True
        native_slowdowns = [case_result.get("ratios", {}).get("candidate_native_slowdown")
                            for diag in by_batch.values() for case_result in diag.get("cases", {}).values()
                            if isinstance(case_result.get("ratios", {}).get("candidate_native_slowdown"), (int, float))]
        native_metrics = {"mean_candidate_native_slowdown": sum(native_slowdowns) / len(native_slowdowns) if native_slowdowns else None,
                          "worst_candidate_native_slowdown": max(native_slowdowns) if native_slowdowns else None,
                          "coverage_cases": len(native_slowdowns)}
        if pair["errors"] or pair["incomplete_reasons"]:
            pair_incomplete = True
            all_incomplete.extend(f"{host}: {reason}" for reason in pair["errors"] + pair["incomplete_reasons"])
        hosts_result[host] = {"status": "failed" if pair_failed else "inconclusive" if pair_incomplete else "passed",
                              "pair_validation": pair, "batches": batch_gates,
                              "startup": startup, "native_proximity": native_metrics}

    compatibility: dict[str, Any]
    candidate_revision = next(iter(candidate_revisions)) if len(candidate_revisions) == 1 else None
    if compatibility_validator is None:
        try:
            from jq_benchmark_compat import validate_compatibility_index
            compatibility_validator = validate_compatibility_index
        except ImportError:
            compatibility_validator = None
    if compatibility_validator:
        compatibility = compatibility_validator(compatibility_path, manifest, candidate_revision=candidate_revision)
    else:
        compatibility = {"status": "inconclusive", "reasons": ["compatibility reader is unavailable"]}
    if compatibility.get("status") == "failed":
        all_case_failures.extend("compatibility: " + str(reason) for reason in compatibility.get("reasons", []))
    elif compatibility.get("status") != "passed":
        all_incomplete.extend("compatibility: " + str(reason) for reason in compatibility.get("reasons", []))

    status = "failed" if all_case_failures or any(v.get("status") == "failed" for v in hosts_result.values()) else "inconclusive" if all_incomplete or len(hosts_result) != 3 or any(v.get("status") != "passed" for v in hosts_result.values()) or compatibility.get("status") != "passed" else "passed"
    input_report_hashes = []
    for input_path in report_paths:
        actual = input_path / "results.json" if input_path.is_dir() else input_path
        try:
            digest = hashlib.sha256(actual.read_bytes()).hexdigest()
        except OSError:
            digest = None
        input_report_hashes.append({"path": str(input_path), "sha256": digest})
    comparison = {"schema_version": 1, "manifest_id": manifest.get("manifest_id"),
                  "manifest_sha256": manifest_digest,
                  "input_reports": input_report_hashes,
                  "hosts": hosts_result, "compatibility": compatibility,
                  "acceptance_status": status, "failed_reasons": list(dict.fromkeys(all_case_failures)),
                  "inconclusive_reasons": list(dict.fromkeys(all_incomplete))}
    output.mkdir(parents=True, exist_ok=True)
    (output / "comparison.json").write_text(json.dumps(comparison, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    (output / "summary.md").write_text(_markdown(comparison), encoding="utf-8")
    return 0 if status == "passed" else 1 if status == "failed" else 2


def _markdown(report: dict[str, Any]) -> str:
    lines = ["# jq benchmark acceptance", "", f"**Status: {report['acceptance_status']}**", "", "## Host outcomes", "",
             "| Host | Status | Batch A speedup GM | Batch B speedup GM |", "| --- | --- | ---: | ---: |"]
    for host, result in sorted(report["hosts"].items()):
        gm_a = result.get("batches", {}).get("A", {}).get("processing_speedup_geometric_mean")
        gm_b = result.get("batches", {}).get("B", {}).get("processing_speedup_geometric_mean")
        lines.append(f"| {host} | {result['status']} | {_fmt(gm_a)} | {_fmt(gm_b)} |")
    lines.extend(["", "## Per-case outcomes", ""])
    for host, result in sorted(report["hosts"].items()):
        for batch, gates in sorted(result.get("batches", {}).items()):
            lines.extend([f"### {host} batch {batch}", "", "| Case | Status | Candidate / baseline time | Candidate / baseline memory |", "| --- | --- | ---: | ---: |"])
            for case_id, case_result in sorted(gates.get("cases", {}).items()):
                lines.append(f"| {case_id} | {case_result.get('status')} | {_fmt(case_result.get('candidate_baseline_time_ratio'))} | {_fmt(case_result.get('candidate_baseline_memory_ratio'))} |")
        for batch, startup in sorted(result.get("startup", {}).items()):
            lines.extend(["", f"Startup {host} batch {batch}: {startup.get('status')}; mean candidate added time {_fmt(startup.get('mean_added_ms'))} ms.", ""])
    for heading, key in (("Known failures", "failed_reasons"), ("Incomplete evidence", "inconclusive_reasons")):
        lines.extend(["", f"## {heading}", ""])
        values = report.get(key, [])
        lines.extend([f"- {value}" for value in values] if values else ["None."])
    lines.extend(["", "## Compatibility", "", f"Status: {report['compatibility'].get('status')}"])
    for reason in report["compatibility"].get("reasons", []):
        lines.append(f"- {reason}")
    return "\n".join(lines) + "\n"


def _fmt(value: Any) -> str:
    return "n/a" if value is None else f"{value:.4f}"
