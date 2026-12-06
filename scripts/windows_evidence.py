"""Artifact and reference validation for Windows runtime evidence."""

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
