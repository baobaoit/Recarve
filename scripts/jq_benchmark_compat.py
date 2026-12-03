"""Validate immutable jq compatibility evidence used by benchmark acceptance.

Index schema (version 1)::

    {"schema_version": 1, "guest_sha256": <manifest guest digest>,
     "reference": {"revision": <Apple Silicon source SHA>,
                   "guest_sha256": <same guest digest>, "path": <native report dir>},
     "reports": {"linux": {"baseline": {"revision": <SHA>, "path": ...},
                            "candidate": {"revision": <SHA>, "path": ...}},
                 "windows": {...}, "intel-macos": {...}},
     "benchmark_references": {<manifest case_id>: {"revision": <reference SHA>,
       "exit_status": <manifest expected exit>,
       "stdout_path": ..., "stdout_sha256": ..., "stderr_path": ..., "stderr_sha256": ...}}}

Each report directory contains the unchanged jq_compat ``results.json`` and
all ``<case>.stdout``/``<case>.stderr`` files. The same native Apple Silicon
report is the byte-for-byte comparator on all three hosts. Paths are relative
to the index file unless absolute. The index binds reports to runtime SHAs;
the baseline SHA must match the frozen manifest and candidate SHA must match
the caller's expected revision.
"""

from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path
from typing import Any

import jq_compat

_SHA = re.compile(r"[0-9a-f]{40}\Z")
_SHA256 = re.compile(r"[0-9a-f]{64}\Z")


def _read_report(
    directory: Path, runtime_ref: str, *, require_binary_sha256: bool = False
) -> tuple[dict[str, Any] | None, list[str]]:
    problems: list[str] = []
    try:
        report = jq_compat.load_report(directory)
    except (ValueError, OSError) as error:
        return None, [str(error)]
    missing = set((*jq_compat.SUITES, *jq_compat.CASES)) - set(report["results"])
    if missing:
        return None, [f"results missing required groups/cases: {sorted(missing)}"]
    metadata_path = directory / "runtime-metadata.json"
    try:
        metadata = json.loads(metadata_path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError) as error:
        return None, [f"cannot read {metadata_path}: {error}"]
    if (not isinstance(metadata, dict) or type(metadata.get("schema_version")) is not int
            or metadata.get("schema_version") != 1):
        return None, [f"{metadata_path} has unsupported schema_version"]
    if metadata.get("runtime_ref") != runtime_ref:
        return None, [f"{metadata_path} runtime_ref does not match indexed revision"]
    digest = hashlib.sha256()
    try:
        files = sorted(
            (item for item in directory.rglob("*") if item.is_file() and item != metadata_path),
            key=lambda item: item.relative_to(directory).as_posix(),
        )
        for item in files:
            digest.update(item.relative_to(directory).as_posix().encode("utf-8"))
            digest.update(b"\0")
            digest.update(item.read_bytes())
    except OSError as error:
        return None, [f"cannot hash report artifacts in {directory}: {error}"]
    if metadata.get("results_sha256") != digest.hexdigest():
        return None, [f"{metadata_path} results_sha256 mismatch"]
    binary_sha = metadata.get("binary_sha256")
    if require_binary_sha256 and (not isinstance(binary_sha, str) or not _SHA256.fullmatch(binary_sha)):
        return None, [f"{metadata_path} must identify the Recarve binary SHA-256"]
    if "binary_sha256" in metadata and (not isinstance(binary_sha, str) or not _SHA256.fullmatch(binary_sha)):
        return None, [f"{metadata_path} binary_sha256 must be a lowercase SHA-256 digest"]
    return report, problems


def _success(record: object, expected_exit: int) -> bool:
    return (jq_compat.validate_result(record, "compatibility") is None
            and record.get("status") == "completed"
            and record.get("exit") == expected_exit) if isinstance(record, dict) else False


def validate_compatibility_index(
    path: Path, manifest: dict, *, candidate_revision: str | None
) -> dict:
    """Return ``{status, reasons, coverage}`` for indexed compatibility evidence.

    Invalid/missing evidence is inconclusive. A valid candidate regression is
    failed. The input reports are never modified.
    """
    reasons: list[str] = []
    coverage: dict[str, Any] = {"hosts": {}, "benchmark_references": {}}
    try:
        index = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError) as error:
        return {"status": "inconclusive", "reasons": [f"cannot read compatibility index: {error}"], "coverage": coverage}
    if not isinstance(index, dict):
        return {"status": "inconclusive", "reasons": ["compatibility index root must be an object"], "coverage": coverage}

    def identity(field: str, expected: str | None = None) -> str | None:
        value = index.get(field)
        if not isinstance(value, str) or not _SHA.fullmatch(value):
            reasons.append(f"{field} must be a full lowercase commit SHA")
            return None
        if expected is not None and value != expected:
            reasons.append(f"{field} does not match pinned identity")
        return value

    if type(index.get("schema_version")) is not int or index["schema_version"] != 1:
        reasons.append("unsupported compatibility index schema_version")
    baseline_expected = manifest.get("baseline_runtime", {}).get("revision") if isinstance(manifest.get("baseline_runtime"), dict) else None
    reference = index.get("reference")
    reference_revision = reference.get("revision") if isinstance(reference, dict) else None
    reference_guest = reference.get("guest_sha256") if isinstance(reference, dict) else None
    guest = None
    assets = manifest.get("asset_records")
    if isinstance(assets, dict) and isinstance(assets.get("guest"), dict):
        guest = assets["guest"].get("sha256")
    if not isinstance(guest, str) or not _SHA256.fullmatch(guest):
        reasons.append("manifest does not pin a valid guest SHA-256")
    if index.get("guest_sha256") != guest or reference_guest != guest:
        reasons.append("compatibility index guest identity does not match manifest")
    baseline_rev = identity("baseline_revision", baseline_expected if isinstance(baseline_expected, str) else None)
    if candidate_revision is None or not _SHA.fullmatch(candidate_revision):
        reasons.append("candidate_revision argument must be a full lowercase commit SHA")
    candidate_rev = identity("candidate_revision", candidate_revision)
    reports = index.get("reports")
    loaded: dict[str, tuple[dict, Path]] = {}
    if not isinstance(reports, dict):
        reasons.append("reports must contain baseline and candidate entries")
        reports = {}
    ref_entry = reference if isinstance(reference, dict) else {}
    ref_dir_raw = ref_entry.get("path")
    ref_dir = Path(ref_dir_raw) if isinstance(ref_dir_raw, str) else None
    if ref_dir is not None and not ref_dir.is_absolute():
        ref_dir = path.parent / ref_dir
    reference_report = None
    if not isinstance(reference_revision, str) or not _SHA.fullmatch(reference_revision):
        reasons.append("reference.revision must be a full lowercase commit SHA")
    if ref_dir is None:
        reasons.append("native Apple Silicon reference report path is missing")
    else:
        reference_report, errors = _read_report(ref_dir, reference_revision or "")
        if errors:
            reasons.extend(f"reference: {error}" for error in errors)
        elif reference_report["runner"] != "Darwin arm64":
            reasons.append("native reference report runner must be Darwin arm64")
        elif not reference_report["results"]:
            reasons.append("native reference report has empty results")

    expected_hosts = ("linux", "windows", "intel-macos")
    failed = False
    for host in expected_hosts if reference_report is not None else ():
        pair = reports.get(host) if isinstance(reports, dict) else None
        if not isinstance(pair, dict):
            reasons.append(f"missing compatibility reports for host {host}")
            continue
        host_loaded: dict[str, tuple[dict, Path]] = {}
        for role in ("baseline", "candidate"):
            entry = pair.get(role)
            expected_rev = baseline_rev if role == "baseline" else candidate_rev
            if not isinstance(entry, dict):
                reasons.append(f"missing {host} {role} report")
                continue
            if entry.get("revision") != expected_rev:
                reasons.append(f"{host} {role} report revision does not match index identity")
                continue
            raw_path = entry.get("path")
            if not isinstance(raw_path, str) or not raw_path:
                reasons.append(f"{host} {role} report path is missing")
                continue
            directory = Path(raw_path)
            if not directory.is_absolute():
                directory = path.parent / directory
            report, errors = _read_report(directory, expected_rev or "", require_binary_sha256=True)
            if errors:
                reasons.extend(f"{host} {role}: {error}" for error in errors)
                continue
            assert report is not None
            if not report["results"]:
                reasons.append(f"{host} {role} report has empty results")
                continue
            host_loaded[role] = (report, directory)
        if len(host_loaded) != 2:
            continue
        # Validate named runner platform so an artifact cannot stand in for another host.
        runner_expect = {"linux": "Linux", "windows": "Windows", "intel-macos": "Darwin"}[host]
        if any(not value[0]["runner"].startswith(runner_expect) for value in host_loaded.values()):
            reasons.append(f"{host} reports have mismatched runner identities")
            continue
        if any(not any(arch in value[0]["runner"].lower() for arch in ("x86_64", "amd64", "x64"))
               for value in host_loaded.values()):
            reasons.append(f"{host} reports must be x86_64/AMD64")
            continue
        host_coverage = {role: {"groups": 0, "cases": 0,
                         "results_sha256": hashlib.sha256((directory / "results.json").read_bytes()).hexdigest()}
                         for role, (_, directory) in host_loaded.items()}
        coverage["hosts"][host] = {"reports": host_coverage, "groups": {}, "cases": {}, "existing_gaps": []}
        base_results = host_loaded["baseline"][0]["results"]
        cand_results = host_loaded["candidate"][0]["results"]
        ref_results = reference_report["results"]
        for name in jq_compat.SUITES:
            ref_pass = _success(ref_results.get(name), 0)
            base_record_valid = jq_compat.validate_result(base_results.get(name), "baseline") is None
            cand_record_valid = jq_compat.validate_result(cand_results.get(name), "candidate") is None
            baseline_pass = _success(base_results.get(name), 0) and ref_pass
            candidate_pass = _success(cand_results.get(name), 0) and ref_pass
            if not base_record_valid or not cand_record_valid:
                reasons.append(f"{host} malformed result for group {name}")
            if not baseline_pass:
                coverage["hosts"][host]["existing_gaps"].append({"kind": "group", "id": name})
            if baseline_pass:
                host_coverage["baseline"]["groups"] += 1
                host_coverage["candidate"]["groups"] += int(candidate_pass)
                if not candidate_pass:
                    reasons.append(f"{host} compatibility group regression: {name}")
                    failed = failed or cand_record_valid
            coverage["hosts"][host]["groups"][name] = {"reference_passed": ref_pass,
                "baseline_passed": baseline_pass, "candidate_passed": candidate_pass}
        expected_exits = {"compile-error": 3, "exit-status": 7}
        for name in jq_compat.CASES:
            expected_exit = expected_exits.get(name, 0)
            ref_pass = _success(ref_results.get(name), expected_exit)
            base_pass = _success(base_results.get(name), expected_exit) and ref_pass
            cand_pass = _success(cand_results.get(name), expected_exit) and ref_pass
            cand_record_valid = jq_compat.validate_result(cand_results.get(name), "candidate") is None
            matches = base_pass and cand_pass
            comparable = base_pass and cand_pass
            for stream in ("stdout", "stderr"):
                try:
                    ref_bytes = (ref_dir / f"{name}.{stream}").read_bytes()
                    if base_pass:
                        base_bytes = (host_loaded["baseline"][1] / f"{name}.{stream}").read_bytes()
                        if base_bytes != ref_bytes:
                            base_pass = False
                    if cand_pass:
                        cand_bytes = (host_loaded["candidate"][1] / f"{name}.{stream}").read_bytes()
                        if cand_bytes != ref_bytes:
                            matches = False
                except OSError as error:
                    reasons.append(f"{host} missing raw {name} {stream}: {error}")
                    matches = False
                    comparable = False
            base_record_valid = jq_compat.validate_result(base_results.get(name), "baseline") is None
            if not base_record_valid or not cand_record_valid:
                reasons.append(f"{host} malformed result for case {name}")
            if not base_pass:
                coverage["hosts"][host]["existing_gaps"].append({"kind": "case", "id": name})
            if base_pass:
                host_coverage["baseline"]["cases"] += 1
                host_coverage["candidate"]["cases"] += int(cand_pass and matches)
            if base_pass and not matches:
                reasons.append(f"{host} compatibility case regression: {name}")
                failed = failed or comparable or (cand_record_valid and not cand_pass)
            coverage["hosts"][host]["cases"][name] = {"reference_passed": ref_pass,
                "baseline_passed": base_pass, "candidate_passed": cand_pass, "matches_reference": matches}

    # Verify raw reference bytes against the digests in the frozen manifest.
    setup_failures = index.get("setup_failures", [])
    if not isinstance(setup_failures, list) or any(not isinstance(item, str) for item in setup_failures):
        reasons.append("setup_failures must be an array of strings")
    elif setup_failures:
        reasons.extend(f"compatibility setup failure: {item}" for item in setup_failures)

    cases = manifest.get("workload_cases", [])
    if not isinstance(cases, list):
        reasons.append("manifest workload_cases must be an array")
    else:
        for case in cases:
            if not isinstance(case, dict):
                continue
            cid = case.get("case_id")
            refs = case.get("reference_hashes")
            if not isinstance(cid, str) or not isinstance(refs, dict):
                reasons.append("benchmark case is missing reference identity")
                continue
            valid = True
            artifacts = index.get("benchmark_references", {})
            artifact = artifacts.get(cid) if isinstance(artifacts, dict) else None
            if not isinstance(artifact, dict):
                reasons.append(f"missing immutable benchmark reference artifacts: {cid}")
                valid = False
            else:
                expected_exit = case.get("expected_exit_status")
                if (isinstance(expected_exit, bool) or not isinstance(expected_exit, int)
                        or artifact.get("exit_status") != expected_exit):
                    reasons.append(f"benchmark {cid} reference exit status mismatch")
                    valid = False
                for stream in ("stdout", "stderr"):
                    rel = artifact.get(f"{stream}_path")
                    expected = refs.get(f"{stream}_sha256")
                    declared = artifact.get(f"{stream}_sha256")
                    if not isinstance(rel, str) or not isinstance(expected, str) or not _SHA256.fullmatch(expected):
                        reasons.append(f"invalid benchmark {cid} {stream} reference")
                        valid = False
                        continue
                    ref_path = Path(rel)
                    if not ref_path.is_absolute():
                        ref_path = path.parent / ref_path
                    try:
                        digest = hashlib.sha256(ref_path.read_bytes()).hexdigest()
                    except OSError as error:
                        reasons.append(f"cannot read benchmark {cid} {stream} reference: {error}")
                        valid = False
                        continue
                    if digest != expected or declared != digest:
                        reasons.append(f"benchmark {cid} {stream} reference digest mismatch")
                        valid = False
                if artifact.get("revision") != reference_revision:
                    reasons.append(f"benchmark {cid} reference revision mismatch")
                    valid = False
            coverage["benchmark_references"][cid] = valid

    status = "failed" if failed else "inconclusive" if reasons else "passed"
    return {"status": status, "reasons": reasons, "coverage": coverage}
