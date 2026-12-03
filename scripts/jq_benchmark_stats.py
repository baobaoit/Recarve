"""Pure statistical diagnostics for one jq benchmark batch."""

from __future__ import annotations

import hashlib
import math
from datetime import datetime
from fractions import Fraction
from pathlib import Path, PurePosixPath
import re
import statistics
import uuid
from collections import defaultdict
from typing import Any

ROLES = ("native", "baseline", "candidate")
PROCESSING = {"filter", "aggregate", "sort", "string", "regex", "stream"}


def _median(values: list[int]) -> float | int:
    return statistics.median(values)


def _p95(values: list[int]) -> int:
    ordered = sorted(values)
    return ordered[math.ceil(0.95 * len(ordered)) - 1]


def summarize_startup(report: dict[str, Any], manifest: dict[str, Any]) -> dict[str, Any]:
    """Summarize startup cases without adding them to processing aggregates."""
    cases = [case for case in manifest.get("workload_cases", [])
             if isinstance(case, dict) and case.get("category") == "startup"]
    samples = report.get("samples") if isinstance(report.get("samples"), list) else []
    result: dict[str, Any] = {"cases": {}, "mean_added_ms": None, "status": "passed",
                              "failed_cases": [], "incomplete_cases": []}
    added_ms: list[float] = []
    for case in cases:
        case_id = case.get("case_id")
        roles: dict[str, Any] = {}
        case_failed = False
        case_incomplete = False
        for role in ROLES:
            phases: dict[str, Any] = {}
            role_samples = [sample for sample in samples if isinstance(sample, dict)
                            and sample.get("case_id") == case_id and sample.get("role") == role]
            for phase in ("initial", "warmup", "measured"):
                rows = [sample for sample in role_samples if sample.get("phase") == phase]
                valid = [sample for sample in rows if sample.get("execution_status") == "completed"
                         and sample.get("correctness") == "passed"
                         and isinstance(sample.get("duration_ns"), int)
                         and not isinstance(sample.get("duration_ns"), bool)
                         and sample["duration_ns"] > 0]
                phase_failures = [sample for sample in rows
                                  if sample.get("execution_status") == "completed"
                                  and sample.get("correctness") == "failed"]
                expected_count = 1 if phase == "initial" else manifest.get("sample_policy", {}).get(phase)
                complete = (isinstance(expected_count, int) and not isinstance(expected_count, bool)
                            and len(rows) == expected_count and len(valid) == expected_count)
                if phase_failures:
                    case_failed = True
                if not complete:
                    case_incomplete = True
                durations = [sample["duration_ns"] for sample in valid]
                phases[phase] = {
                    "coverage": "complete" if complete else "incomplete",
                    "expected_samples": expected_count,
                    "observed_samples": len(rows),
                    "valid_samples": len(valid),
                    "median_ns": _median(durations) if durations else None,
                    "p95_ns": _p95(durations) if durations else None,
                    "failed_samples": [sample.get("sample_id") for sample in phase_failures],
                }
            roles[role] = phases
        baseline = roles["baseline"]["measured"]["median_ns"]
        candidate = roles["candidate"]["measured"]["median_ns"]
        native = roles["native"]["measured"]["median_ns"]
        regression = candidate / baseline if candidate is not None and baseline is not None and baseline > 0 else None
        native_added = (candidate - native) / 1_000_000 if candidate is not None and native is not None else None
        if regression is not None and regression > 1.10:
            case_failed = True
        if regression is None or native_added is None:
            case_incomplete = True
        if native_added is not None:
            added_ms.append(native_added)
        case_status = "failed" if case_failed else "inconclusive" if case_incomplete else "passed"
        result["cases"][case_id] = {
            "roles": roles,
            "candidate_baseline_time_ratio": regression,
            "candidate_native_added_ms": native_added,
            "regression_gate": "passed" if regression is not None and regression <= 1.10 else
                               "failed" if regression is not None else "inconclusive",
            "status": case_status,
        }
        if case_failed:
            result["failed_cases"].append(case_id)
        elif case_incomplete:
            result["incomplete_cases"].append(case_id)
    if added_ms:
        result["mean_added_ms"] = statistics.mean(added_ms)
    if result["failed_cases"]:
        result["status"] = "failed"
    elif result["incomplete_cases"]:
        result["status"] = "inconclusive"
    return result


def validate_batch_pair(
    report_a: dict[str, Any], report_b: dict[str, Any], manifest: dict[str, Any],
    report_dir_a: Path | None = None, report_dir_b: Path | None = None,
) -> dict[str, Any]:
    """Validate two independent, identity-matched batches and compute drift."""
    diagnostics = {
        "A": diagnose_batch(report_a, manifest, report_dir_a),
        "B": diagnose_batch(report_b, manifest, report_dir_b),
    }
    errors: list[str] = []
    incomplete: list[str] = []
    failures: list[str] = []
    if report_a.get("batch_id") != "A" or report_b.get("batch_id") != "B":
        errors.append("paired reports must contain exactly batch A and batch B")
    if report_a.get("report_id") == report_b.get("report_id"):
        errors.append("batch A and B must have distinct report_id values")
    if report_a.get("manifest_id") != report_b.get("manifest_id"):
        errors.append("batch manifest identities differ")
    if report_a.get("manifest_sha256") != report_b.get("manifest_sha256"):
        errors.append("batch manifest file hashes differ")
    if report_a.get("sample_policy") != report_b.get("sample_policy"):
        errors.append("batch sample policies differ")
    if report_a.get("cases") != report_b.get("cases"):
        errors.append("batch case inventories differ")
    if report_a.get("executable_identities") != report_b.get("executable_identities"):
        errors.append("executable identities differ across batches")
    host_a = report_a.get("host") if isinstance(report_a.get("host"), dict) else {}
    host_b = report_b.get("host") if isinstance(report_b.get("host"), dict) else {}
    host_fields = ("platform", "architecture", "runner_label", "runner_image_version", "cpu_model",
                   "logical_cpu_count", "os_version", "measurement_environment")
    for field in host_fields:
        if host_a.get(field) != host_b.get(field):
            errors.append(f"host {field} differs across batches")
    for batch_name, diagnostic in diagnostics.items():
        if diagnostic["status"] == "failed":
            failures.extend(f"batch {batch_name}: {case}" for case in diagnostic["failed_cases"])
        if diagnostic["report_validation"]["errors"]:
            errors.extend(f"batch {batch_name}: {message}" for message in diagnostic["report_validation"]["errors"])
        if diagnostic["report_validation"]["incomplete"]:
            incomplete.extend(f"batch {batch_name}: {message}" for message in diagnostic["report_validation"]["incomplete"])
        if diagnostic["status"] == "inconclusive":
            incomplete.extend(f"batch {batch_name}: {case}" for case in diagnostic["incomplete_cases"])

    comparable = not errors and all(batch["status"] == "passed" for batch in diagnostics.values())
    stability: dict[str, Any] = {}
    for case in manifest.get("workload_cases", []):
        if not isinstance(case, dict) or not isinstance(case.get("case_id"), str):
            continue
        case_id = case["case_id"]
        case_stability: dict[str, Any] = {}
        for role in ROLES:
            median_a = diagnostics["A"]["cases"].get(case_id, {}).get("roles", {}).get(role, {}).get("median_ns")
            median_b = diagnostics["B"]["cases"].get(case_id, {}).get("roles", {}).get(role, {}).get("median_ns")
            drift = Fraction(max(median_a, median_b)) / Fraction(min(median_a, median_b)) - 1 if (
                comparable and isinstance(median_a, (int, float)) and not isinstance(median_a, bool) and median_a > 0
                and isinstance(median_b, (int, float)) and not isinstance(median_b, bool) and median_b > 0
            ) else None
            if drift is None:
                incomplete.append(f"stability missing valid medians: {case_id}/{role}")
            elif drift > Fraction(1, 10):
                incomplete.append(f"batch drift exceeds 10%: {case_id}/{role} ({float(drift):.12g})")
            case_stability[role] = {"median_a_ns": median_a, "median_b_ns": median_b,
                                    "drift": float(drift) if drift is not None else None,
                                    "status": "passed" if drift is not None and drift <= Fraction(1, 10)
                                    else "inconclusive"}
        stability[case_id] = case_stability

    incomplete = list(dict.fromkeys(incomplete))
    errors = list(dict.fromkeys(errors))
    failures = list(dict.fromkeys(failures))
    status = "failed" if failures else "inconclusive" if errors or incomplete else "passed"
    return {"status": status, "errors": errors, "incomplete_reasons": incomplete,
            "failed_cases": failures, "batches": diagnostics, "stability": stability}


def validate_measurement_batch(
    report: object, manifest: dict[str, Any], report_dir: Path | None = None,
) -> dict[str, list[str]]:
    """Validate one batch's immutable identity, inventory, samples and artifacts.

    Partial reports remain readable: missing rounds are returned under
    ``incomplete`` while malformed or contradictory fields are returned under
    ``errors``. Callers can retain both sets of evidence after interruption.
    """
    errors: list[str] = []
    incomplete: list[str] = []
    if not isinstance(report, dict):
        return {"errors": ["report root must be an object"], "incomplete": []}

    def error(message: str) -> None:
        errors.append(message)

    def missing(message: str) -> None:
        incomplete.append(message)

    if report.get("schema_version") != 1 or isinstance(report.get("schema_version"), bool):
        error("schema_version must be supported version 1")
    report_id = report.get("report_id")
    try:
        uuid.UUID(report_id) if isinstance(report_id, str) else None
    except ValueError:
        report_id = None
    if not isinstance(report_id, str) or not report_id:
        error("report_id must be a UUID")
    if report.get("batch_id") not in ("A", "B"):
        error("batch_id must be A or B")
    if report.get("manifest_id") != manifest.get("manifest_id"):
        error("manifest_id does not match the supplied manifest")
    if not isinstance(report.get("manifest_sha256"), str) or re.fullmatch(r"[0-9a-f]{64}", report["manifest_sha256"]) is None:
        error("manifest_sha256 must be a lowercase SHA-256 digest")
    if report.get("sample_policy") != manifest.get("sample_policy"):
        error("sample_policy differs from the supplied manifest")
    created_at = report.get("created_at")
    try:
        datetime.fromisoformat(created_at.replace("Z", "+00:00")) if isinstance(created_at, str) else None
    except ValueError:
        created_at = None
    if not isinstance(created_at, str) or not created_at.endswith("Z"):
        error("created_at must be a UTC timestamp ending in Z")
    status = report.get("collection_status")
    if status not in ("running", "passed", "failed", "incomplete"):
        error("collection_status is unsupported")
    elif status in ("running", "incomplete"):
        missing("collection has not reached a terminal state")

    host = report.get("host")
    if not isinstance(host, dict):
        error("host identity must be an object")
        host = {}
    if host.get("platform") not in ("Linux", "Windows", "Darwin"):
        error("host platform is unsupported")
    if host.get("architecture") not in ("x86_64", "AMD64"):
        error("host architecture must be x86_64 or AMD64")
    for field in ("runner_label", "runner_image_version", "cpu_model", "os_version", "runner_instance_id"):
        if not isinstance(host.get(field), str) or not host[field].strip():
            error(f"host {field} must be a non-empty string")
    cpu_count = host.get("logical_cpu_count")
    if not isinstance(cpu_count, int) or isinstance(cpu_count, bool) or cpu_count <= 0:
        error("host logical_cpu_count must be a positive integer")
    environment = host.get("measurement_environment")
    if not isinstance(environment, dict) or any(not isinstance(k, str) or not isinstance(v, str) for k, v in environment.items()):
        error("host measurement_environment must contain string values")
    for field in ("workflow_run_id", "job_id"):
        if host.get(field) is not None and not isinstance(host.get(field), str):
            error(f"host {field} must be a string or null")

    cases = manifest.get("workload_cases")
    expected_cases = [c.get("case_id") for c in cases if isinstance(c, dict)] if isinstance(cases, list) else []
    report_cases = report.get("cases")
    if (not isinstance(report_cases, list) or not all(isinstance(case_id, str) for case_id in report_cases)
            or len(report_cases) != len(set(report_cases)) or report_cases != expected_cases):
        error("case inventory must exactly match the manifest without duplicates")

    assets = manifest.get("asset_records") if isinstance(manifest.get("asset_records"), dict) else {}
    expected_guest = assets.get("guest", {}).get("sha256") if isinstance(assets.get("guest"), dict) else None
    expected_baseline = manifest.get("baseline_runtime") if isinstance(manifest.get("baseline_runtime"), dict) else {}
    identities = report.get("executable_identities")
    if not isinstance(identities, list) or [row.get("role") if isinstance(row, dict) else None for row in identities] != list(ROLES):
        error("executable_identities must contain native, baseline and candidate in order")
        identities = []
    expected_native_asset = {"Linux": "linux-native", "Windows": "windows-native", "Darwin": "intel-macos-native"}.get(host.get("platform"))
    for identity in identities:
        role = identity.get("role")
        if not isinstance(identity.get("executable_sha256"), str) or re.fullmatch(r"[0-9a-f]{64}", identity["executable_sha256"]) is None:
            error(f"{role} executable_sha256 must be a lowercase SHA-256 digest")
        if not isinstance(identity.get("asset_revision_identifier"), str) or not identity["asset_revision_identifier"]:
            error(f"{role} asset_revision_identifier is required")
        if not isinstance(identity.get("version_output"), str) or not identity["version_output"]:
            error(f"{role} version_output is required")
        if role == "native":
            asset = assets.get(expected_native_asset, {})
            if not isinstance(asset, dict):
                asset = {}
            if identity.get("asset_revision_identifier") != manifest.get("jq_source_commit") or identity.get("executable_sha256") != asset.get("sha256"):
                error("native executable identity differs from the pinned host asset")
            continue
        if identity.get("full_source_sha") != identity.get("asset_revision_identifier") or re.fullmatch(r"[0-9a-f]{40}", str(identity.get("full_source_sha", ""))) is None:
            error(f"{role} full_source_sha must match its asset/revision identifier")
        for field in ("lockfile_sha256", "jq_guest_sha256"):
            if not isinstance(identity.get(field), str) or re.fullmatch(r"[0-9a-f]{64}", identity[field]) is None:
                error(f"{role} {field} must be a lowercase SHA-256 digest")
        if identity.get("jq_guest_sha256") != expected_guest:
            error(f"{role} jq_guest_sha256 differs from the pinned guest")
        if not isinstance(identity.get("rust_c_compiler_versions"), dict) or not all(
            isinstance(identity["rust_c_compiler_versions"].get(key), str) and identity["rust_c_compiler_versions"][key]
            for key in ("rustc", "c_compiler")
        ):
            error(f"{role} compiler versions are incomplete")
        if not isinstance(identity.get("build_profile_and_flags"), list) or not all(
            isinstance(item, str) for item in identity["build_profile_and_flags"]
        ):
            error(f"{role} build_profile_and_flags must be an array of strings")
        if not isinstance(identity.get("target_triple"), str) or not identity["target_triple"]:
            error(f"{role} target_triple is required")
        if not isinstance(identity.get("distributable_filename"), str) or not identity["distributable_filename"]:
            error(f"{role} distributable_filename is required")
        unicorn = identity.get("unicorn_source")
        if not isinstance(unicorn, dict) or unicorn.get("version") != "2.1.5":
            error(f"{role} unicorn_source provenance is required")
        elif role == "baseline":
            if identity.get("full_source_sha") != expected_baseline.get("revision") or identity.get("lockfile_sha256") != expected_baseline.get("lockfile_sha256"):
                error("baseline executable identity differs from the pinned runtime")
            if unicorn != expected_baseline.get("unicorn_source"):
                error("baseline Unicorn provenance differs from the manifest")
        elif unicorn.get("kind") != "vendored" or not isinstance(unicorn.get("vendor_tree_oid"), str) or re.fullmatch(r"[0-9a-f]{40}", unicorn.get("vendor_tree_oid", "")) is None:
            error("candidate Unicorn provenance must identify a full vendored tree")

    if not isinstance(report.get("calibration_evidence_references"), list):
        error("calibration_evidence_references must be an array")
    if not isinstance(report.get("setup_failures"), list):
        error("setup_failures must be an array")
    if not isinstance(report.get("compatibility_evidence_references"), list):
        error("compatibility_evidence_references must be an array")

    policy = manifest.get("sample_policy")
    counts = {"initial": 1, "warmup": policy.get("warmup"), "measured": policy.get("measured")} if isinstance(policy, dict) else {}
    orders = policy.get("execution_orders") if isinstance(policy, dict) else None
    expected_orders = ({tuple(order) for order in orders}
                       if isinstance(orders, list) and all(isinstance(order, list)
                          and all(isinstance(role, str) for role in order) for order in orders)
                       else set())
    if len(expected_orders) != 6 or any(set(order) != set(ROLES) for order in expected_orders):
        error("sample policy must declare all six role orderings")
    samples = report.get("samples")
    if not isinstance(samples, list):
        error("samples must be an array")
        samples = []
    seen_ids: set[str] = set()
    seen_keys: set[tuple[str, str, int, str]] = set()
    round_roles: dict[tuple[str, str, int], set[str]] = defaultdict(set)
    case_by_id = {case["case_id"]: case for case in cases
                  if isinstance(case, dict) and isinstance(case.get("case_id"), str)}
    expected_metric = ("peak_committed_process_bytes" if host.get("platform") == "Windows"
                       else "peak_resident_bytes")
    batch_id = report.get("batch_id")
    for index, sample in enumerate(samples):
        prefix = f"samples[{index}]"
        if not isinstance(sample, dict):
            error(f"{prefix} must be an object")
            continue
        sample_id = sample.get("sample_id")
        if not isinstance(sample_id, str) or not sample_id:
            error(f"{prefix}.sample_id is required")
        elif sample_id in seen_ids:
            error(f"duplicate sample_id: {sample_id}")
        seen_ids.add(sample_id) if isinstance(sample_id, str) else None
        case_id, role, phase = sample.get("case_id"), sample.get("role"), sample.get("phase")
        if not isinstance(case_id, str) or case_id not in case_by_id:
            error(f"{prefix} references unknown case_id {case_id!r}")
            continue
        if role not in ROLES:
            error(f"{prefix}.role is unsupported")
            continue
        if sample.get("batch_id") != batch_id:
            error(f"{prefix}.batch_id differs from its report")
        if not isinstance(phase, str) or phase not in counts or not isinstance(counts.get(phase), int) or isinstance(counts.get(phase), bool):
            error(f"{prefix}.phase is unsupported")
            continue
        round_index = sample.get("round_index")
        if not isinstance(round_index, int) or isinstance(round_index, bool) or not 0 <= round_index < counts[phase]:
            error(f"{prefix}.round_index is outside the declared phase")
            continue
        key = (case_id, phase, round_index, role)
        if key in seen_keys:
            error(f"duplicate sample round: {case_id}/{phase}/{round_index}/{role}")
        seen_keys.add(key)
        round_roles[(case_id, phase, round_index)].add(role)
        execution_order = sample.get("execution_order")
        if (not isinstance(execution_order, list) or not all(isinstance(item, str) for item in execution_order)
                or tuple(execution_order) not in expected_orders or role not in execution_order
                or not isinstance(orders, list) or not orders
                or tuple(execution_order) != tuple(orders[round_index % len(orders)])):
            error(f"{prefix}.execution_order is not a declared role permutation")
        started_at = sample.get("started_at")
        try:
            datetime.fromisoformat(started_at.replace("Z", "+00:00")) if isinstance(started_at, str) else None
        except ValueError:
            started_at = None
        if not isinstance(started_at, str) or not started_at.endswith("Z"):
            error(f"{prefix}.started_at must be a UTC timestamp ending in Z")
        execution_status = sample.get("execution_status")
        if execution_status not in ("completed", "timeout", "launch_error", "measurement_error", "interrupted"):
            error(f"{prefix}.execution_status is unsupported")
        duration = sample.get("duration_ns")
        if duration is not None and (not isinstance(duration, int) or isinstance(duration, bool) or duration <= 0):
            error(f"{prefix}.duration_ns must be positive or null")
        if execution_status == "completed" and duration is None:
            error(f"{prefix}.duration_ns is required for a completed process")
        exit_status = sample.get("exit_status")
        if exit_status is not None and (not isinstance(exit_status, int) or isinstance(exit_status, bool)):
            error(f"{prefix}.exit_status must be an integer or null")
        if sample.get("correctness") not in ("passed", "failed"):
            error(f"{prefix}.correctness must be passed or failed")
        case = case_by_id[case_id]
        references = case.get("reference_hashes")
        if sample.get("correctness") == "passed" and isinstance(references, dict):
            if (execution_status != "completed" or exit_status != case.get("expected_exit_status")
                    or any(not isinstance(references.get(field), str)
                           or sample.get(field) != references[field]
                           for field in ("stdout_sha256", "stderr_sha256"))):
                error(f"{prefix} claims correctness without matching the frozen reference")
        if phase == "measured" and case.get("size_class") == "large" and execution_status == "completed":
            peak = sample.get("peak_memory_bytes")
            if type(peak) is not int or peak <= 0 or sample.get("memory_metric") != expected_metric:
                missing(f"{prefix} has no usable {expected_metric} measurement")
        if "error_details" not in sample:
            error(f"{prefix}.error_details is required")

        for path_field, hash_field in (("stdout_path", "stdout_sha256"), ("stderr_path", "stderr_sha256")):
            relative = sample.get(path_field)
            digest = sample.get(hash_field)
            if not isinstance(relative, str) or not relative or "\\" in relative or ":" in relative:
                error(f"{prefix}.{path_field} must be a safe relative POSIX path")
                continue
            path = PurePosixPath(relative)
            if path.is_absolute() or path.as_posix() != relative or any(part in ("", ".", "..") for part in path.parts):
                error(f"{prefix}.{path_field} must remain inside the report directory")
                continue
            if digest is not None and (not isinstance(digest, str) or re.fullmatch(r"[0-9a-f]{64}", digest) is None):
                error(f"{prefix}.{hash_field} must be a lowercase SHA-256 digest or null")
                continue
            if report_dir is not None:
                root = report_dir.resolve()
                artifact = root.joinpath(*path.parts)
                try:
                    artifact.resolve().relative_to(root)
                except ValueError:
                    error(f"{prefix}.{path_field} resolves outside the report directory")
                    continue
                if artifact.is_file():
                    try:
                        actual = hashlib.sha256(artifact.read_bytes()).hexdigest()
                    except OSError as read_error:
                        error(f"{prefix}.{path_field} cannot be read: {read_error}")
                        continue
                    if digest != actual:
                        error(f"{prefix}.{hash_field} does not match its artifact")
                elif execution_status == "completed":
                    error(f"{prefix}.{path_field} is missing for a completed process")

    for case_id in expected_cases:
        for phase, count in counts.items():
            if not isinstance(count, int) or isinstance(count, bool) or count < 1:
                error(f"sample policy {phase} count is invalid")
                continue
            for round_index in range(count):
                roles = round_roles.get((case_id, phase, round_index), set())
                if roles != set(ROLES):
                    missing(f"incomplete round: {case_id}/{phase}/{round_index}")
    if incomplete:
        incomplete.insert(0, "sample coverage is incomplete")
    return {"errors": list(dict.fromkeys(errors)), "incomplete": list(dict.fromkeys(incomplete))}


def diagnose_batch(
    report: dict[str, Any], manifest: dict[str, Any], report_dir: Path | None = None,
) -> dict[str, Any]:
    """Summarize measured samples in a collector report against its frozen manifest.

    Returns raw, unrounded numbers. A known failed sample marks its case failed;
    absent, malformed, or incompatible evidence is reported as inconclusive.
    """
    validation = validate_measurement_batch(report, manifest, report_dir)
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
                if status != "completed":
                    failure_rows.append(row)
                    case_incomplete = True
                    continue
                if row.get("correctness") != "passed":
                    failure_rows.append(row)
                    case_failed = True
                    continue
                duration = row.get("duration_ns")
                if isinstance(duration, int) and not isinstance(duration, bool) and duration > 0:
                    valid.append(row)
                else:
                    failure_rows.append({**row, "diagnostic_error": "duration_ns must be a positive integer"})
                    case_incomplete = True
            expected_count = manifest.get("sample_policy", {}).get("measured")
            dup_rows = [r for r in rows if r.get("sample_id") in duplicate_ids or
                        (isinstance(r.get("round_index"), int) and not isinstance(r.get("round_index"), bool)
                         and (case_id, role, r.get("round_index")) in duplicate_rounds)]
            coverage_ok = (isinstance(expected_count, int) and not isinstance(expected_count, bool)
                           and len(rows) == expected_count and len(valid) == expected_count
                           and not dup_rows and {r.get("round_index") for r in rows} == set(range(expected_count)))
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
    if validation["errors"]:
        incomplete.append("<report_validation>")
    incomplete.extend(validation["incomplete"])
    status = "failed" if failed_cases else "inconclusive" if incomplete else "passed"
    return {"batch_id": report.get("batch_id"), "manifest_id": manifest.get("manifest_id"),
            "status": status, "failed_cases": failed_cases, "incomplete_cases": list(dict.fromkeys(incomplete)),
            "cases": result_cases,
            "processing_speedup_geometric_mean": gm,
            "processing_speedup_coverage": {"expected_cases": len(processing_ids), "included_cases": len(gm_values), "missing_cases": gm_missing},
            "duplicate_sample_ids": sorted(duplicate_ids),
            "duplicate_measured_rounds": [{"case_id": c, "role": r, "round_index": n} for c, r, n in sorted(duplicate_rounds, key=str)],
            "duplicate_report_cases": duplicate_report_cases,
            "report_validation": validation}
