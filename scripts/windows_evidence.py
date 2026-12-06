"""Artifact and reference validation for Windows runtime evidence."""

from collections import Counter, defaultdict
from datetime import datetime
import hashlib
import json
import os
from pathlib import Path, PureWindowsPath
import re


class EvidenceError(ValueError):
    """An input or record cannot support a correctness claim."""


def read_object(path):
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as error:
        raise EvidenceError(f"{path}: {error}") from error
    return object_record(value, str(path))


def object_record(value, label):
    if not isinstance(value, dict):
        raise EvidenceError(f"{label} must be an object")
    return value


def required_text(record, field):
    value = record.get(field)
    if not isinstance(value, str) or not value:
        raise EvidenceError(f"{field} must be a nonempty string")
    return value


def required_digest(record, field):
    value = required_text(record, field)
    if not re.fullmatch(r"[0-9a-f]{64}", value):
        raise EvidenceError(f"{field} must be a lowercase SHA-256 digest")
    return value


def required_int(record, field, minimum=None):
    value = record.get(field)
    if type(value) is not int or minimum is not None and value < minimum:
        raise EvidenceError(f"{field} has an invalid integer value")
    return value


def artifact_path(root, name):
    candidate = Path(name)
    if candidate.is_absolute() or PureWindowsPath(name).anchor:
        raise EvidenceError(f"artifact path must be relative: {name}")
    root = root.resolve()
    try:
        path = (root / candidate).resolve()
    except (OSError, ValueError) as error:
        raise EvidenceError(f"invalid artifact path: {name}") from error
    if path == root or not path.is_relative_to(root):
        raise EvidenceError(f"artifact path leaves its directory: {name}")
    return path


def artifact(root, path):
    path = path.resolve()
    try:
        relative = path.relative_to(root.resolve()).as_posix()
        with path.open("rb") as stream:
            digest = hashlib.file_digest(stream, "sha256").hexdigest()
            size = os.fstat(stream.fileno()).st_size
    except (OSError, ValueError) as error:
        raise EvidenceError(f"{path}: {error}") from error
    return {"path": relative, "sha256": digest, "size_bytes": size}


def verify_artifact(root, record):
    record = object_record(record, "artifact")
    path = artifact_path(root, required_text(record, "path"))
    expected = required_digest(record, "sha256")
    size = required_int(record, "size_bytes", minimum=0)
    observed = artifact(root, path)
    if observed["sha256"] != expected or observed["size_bytes"] != size:
        raise EvidenceError(f"artifact digest or size mismatch: {record['path']}")
    return path


def hex_bytes(record, field):
    value = record.get(field)
    if not isinstance(value, str) or not re.fullmatch(r"(?:[0-9a-fA-F]{2})*", value):
        raise EvidenceError(f"{field} must be an even-length hexadecimal string")
    return bytes.fromhex(value)


def substitutions(records):
    if not isinstance(records, list):
        raise EvidenceError("path_substitutions must be an array")
    for record in records:
        record = object_record(record, "path substitution")
        stream = required_text(record, "stream")
        if stream not in ("stdout", "stderr"):
            raise EvidenceError("path substitution stream must be stdout or stderr")
        role = required_text(record, "role")
        old, new = hex_bytes(record, "from_hex"), hex_bytes(record, "to_hex")
        if not old:
            raise EvidenceError("path substitution source must not be empty")
        count = required_int(record, "expected_count", minimum=1)
        yield stream, role, old, new, count


def verify_reference(root, reference):
    reference = object_record(reference, "reference")
    required_text(reference, "id")
    required_text(reference, "host_id")
    if reference.get("kind") not in ("apple_silicon", "native_windows_jq"):
        raise EvidenceError("unsupported reference kind")
    required_digest(reference, "program_sha256")
    required_int(reference, "exit_status")
    tuple(substitutions(reference.get("path_substitutions")))
    for stream in ("stdout", "stderr"):
        verify_artifact(root, reference.get(stream))


def compare_captures(reference, role, paths, exit_status):
    """Return mismatch reasons without rewriting either captured stream."""
    rules = tuple(substitutions(reference.get("path_substitutions")))
    reasons = []
    for stream in ("stdout", "stderr"):
        path = paths.get(stream)
        if path is None:
            reasons.append(f"{stream} capture unavailable")
            continue
        try:
            content = path.read_bytes()
        except OSError as error:
            reasons.append(f"{stream} capture unavailable: {error}")
            continue
        for channel, applies_to, old, new, count in rules:
            if (channel, applies_to) == (stream, role):
                if content.count(old) != count:
                    reasons.append(f"{stream} path substitution count mismatch")
                    break
                content = content.replace(old, new)
        else:
            expected = object_record(reference.get(stream), stream)
            if (len(content) != required_int(expected, "size_bytes", minimum=0)
                    or hashlib.sha256(content).hexdigest() != required_digest(expected, "sha256")):
                reasons.append(f"{stream} differs from reference")
    if type(exit_status) is not int or exit_status != required_int(reference, "exit_status"):
        reasons.append("exit status differs from reference")
    return reasons


DIAGNOSTIC_SCOPES = frozenset((
    "bridge", "guest_memory", "allocation", "host_io", "mapping", "other_host_call",
))
DIAGNOSTIC_ENVELOPE = "guest.execute"


def read_diagnostic_capture(path, revision):
    capture = read_object(path)
    case = required_text(capture, "case_id")
    if capture.get("schema_version") != 1 or capture.get("runtime_revision") != revision:
        raise EvidenceError(f"{path}: diagnostic revision or schema does not match")
    required_int(capture, "measurement_overhead_ns", minimum=0)
    records = capture.get("operations")
    if not isinstance(records, list) or not records:
        raise EvidenceError(f"{path}: diagnostic operations are missing")
    intervals = defaultdict(dict)
    scopes = {}
    for record in records:
        row = object_record(record, "diagnostic operation")
        operation = required_text(row, "operation")
        scope = required_text(row, "scope")
        parent = row.get("parent_operation")
        mode = row.get("timing_mode")
        count = required_int(row, "call_count", minimum=1)
        duration = required_int(row, "total_duration_ns", minimum=0)
        if (row.get("case_id") != case or row.get("runtime_revision") != revision
                or scope not in DIAGNOSTIC_SCOPES or scope != scopes.setdefault(operation, scope)
                or (parent is not None and (not isinstance(parent, str) or not parent or parent == operation))
                or mode not in ("inclusive", "exclusive")):
            raise EvidenceError(f"{path}: malformed diagnostic operation {operation}")
        pair = intervals[operation, parent]
        if mode in pair:
            raise EvidenceError(f"{path}: duplicate diagnostic operation {operation}")
        pair[mode] = (count, duration)

    unassigned = Counter()
    child_time = Counter()
    exclusive_totals = Counter()
    calls = Counter()
    for (operation, parent), pair in intervals.items():
        if set(pair) != {"inclusive", "exclusive"}:
            raise EvidenceError(f"{path}: missing timing mode for {operation}")
        (count, inclusive), (exclusive_count, exclusive) = pair["inclusive"], pair["exclusive"]
        if count != exclusive_count or inclusive < exclusive:
            raise EvidenceError(f"{path}: inconsistent timing for {operation}")
        unassigned[operation] += inclusive - exclusive
        if parent is not None:
            child_time[parent] += inclusive
        if operation != DIAGNOSTIC_ENVELOPE:
            calls[operation] += count
            exclusive_totals[operation] += exclusive
    if any(parent not in scopes or elapsed > unassigned[parent]
           for parent, elapsed in child_time.items()):
        raise EvidenceError(f"{path}: nested diagnostic durations overlap")
    return case, calls, exclusive_totals


def freeze_targets(root, manifest, diagnostics, frozen_at):
    manifest_id = required_digest(manifest, "manifest_id")
    revision = required_text(manifest, "baseline_revision")
    if not re.fullmatch(r"[0-9a-f]{40}", revision):
        raise EvidenceError("baseline_revision is not a full Git SHA")
    try:
        timestamp = datetime.fromisoformat(frozen_at)
        if timestamp.utcoffset() is None or timestamp.utcoffset().total_seconds():
            raise ValueError("UTC offset required")
    except (TypeError, ValueError) as error:
        raise EvidenceError("diagnostic freeze time must be a UTC timestamp") from error
    resource_cases = sorted(case["id"] for case in manifest["cases"]
                            if case["category"] in ("processing", "allocation"))
    if not isinstance(diagnostics, list) or not diagnostics or not resource_cases:
        raise EvidenceError("resource diagnostic artifacts and cases are required")
    totals = Counter()
    captures = Counter()
    case_calls = defaultdict(Counter)
    paths = set()
    for record in diagnostics:
        path = verify_artifact(root, record)
        if path in paths:
            raise EvidenceError(f"duplicate diagnostic capture {path}")
        paths.add(path)
        case, calls, times = read_diagnostic_capture(path, revision)
        if case not in resource_cases:
            raise EvidenceError(f"unexpected resource diagnostic case {case}")
        captures[case] += 1
        case_calls[case].update(calls)
        totals.update(times)
    if set(captures) != set(resource_cases) or len(set(captures.values())) != 1:
        raise EvidenceError("resource cases must have equal, nonzero diagnostic invocation counts")
    ranked = sorted((operation for operation in totals if totals[operation] > 0),
                    key=lambda operation: (-totals[operation], operation))[:3]
    targets = [{"case_id": case, "operation": operation, "rank": rank,
                "total_duration_ns": totals[operation]}
               for rank, operation in enumerate(ranked, 1)
               for case in resource_cases if case_calls[case][operation] > 0]
    return {"schema_version": 1, "manifest_id": manifest_id, "baseline_revision": revision,
            "frozen_at": frozen_at, "resource_case_ids": resource_cases,
            "diagnostic_artifacts": diagnostics, "targets": targets}


def verify_targets(root, manifest, record):
    record = object_record(record, "performance target set")
    if (record.get("schema_version") != 1 or record.get("manifest_id") != manifest["manifest_id"]
            or record.get("baseline_revision") != manifest["baseline_revision"]):
        raise EvidenceError("target schema, manifest or baseline identity does not match")
    expected = freeze_targets(root, manifest, record.get("diagnostic_artifacts"), record.get("frozen_at"))
    if (record.get("resource_case_ids") != expected["resource_case_ids"]
            or record.get("targets") != expected["targets"]):
        raise EvidenceError("target ranking or case links do not match pinned diagnostics")
    return {row["case_id"] for row in expected["targets"]}


def verify_trial(root, trial, case_ids):
    trial = object_record(trial, "trial")
    required_text(trial, "id")
    required_text(trial, "hypothesis")
    required_text(trial, "reason")
    if (trial.get("kind") not in ("memory", "allocation", "file_io", "other_resource", "compute")
            or trial.get("decision") not in ("adopt", "reject", "defer")):
        raise EvidenceError("invalid trial kind or decision")
    control = required_text(trial, "control_revision")
    candidate = trial.get("candidate_revision")
    if (not re.fullmatch(r"[0-9a-f]{40}", control)
            or candidate is not None and
            (not isinstance(candidate, str) or not re.fullmatch(r"[0-9a-f]{40}", candidate)
             or candidate == control)):
        raise EvidenceError("invalid trial revision pair")
    targets = trial.get("target_case_ids")
    if (not isinstance(targets, list) or not targets
            or any(not isinstance(case, str) or case not in case_ids for case in targets)
            or len(set(targets)) != len(targets)):
        raise EvidenceError("invalid trial target cases")
    diagnostics = trial.get("diagnostic_artifacts")
    if not isinstance(diagnostics, list):
        raise EvidenceError("trial diagnostic_artifacts must be an array")
    comparison = trial.get("comparison_artifact")
    if trial["decision"] == "adopt" and (candidate is None or not diagnostics or comparison is None):
        raise EvidenceError("adoption requires a candidate, diagnostics and a comparison")
    records = [*diagnostics, *([comparison] if comparison is not None else [])]
    for record in records:
        verify_artifact(root, record)
    return records
