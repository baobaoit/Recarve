"""Enumerate and evaluate the frozen Windows compatibility inventory.

The inventory is validated against pinned definitions before any result is
read. Baseline and candidate replay trees use one directory per suite and
host::

    <root>/jq/<host>/                       jq_compat report directory
    <root>/arm64_fixture/<host>/            windows_reference_replay report
    <root>/windows_resource/windows/        windows_resource_replay report
    <root>/additional_cli/windows/          windows_additional_cli_replay report

Native references are read from their own roots. Each referenced stream and
program artifact is copied into the output directory so the evidence document
stays self-contained. Missing required rows, captures, reports or mismatched
references make the result incomplete; an observed candidate regression makes
it failed.
"""

from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
import re
import shutil
import sys

import jq_compat
import windows_reference_replay
import windows_resource_replay
from windows_evidence import (
    EvidenceError, artifact, artifact_path, compare_captures, object_record,
    read_object, required_digest, required_int, required_text, verify_artifact,
    verify_reference,
)


HOSTS = ("windows", "linux", "intel_macos")
SUITES = ("jq", "arm64_fixture", "windows_resource", "additional_cli")
HOST_RUNNERS = {
    "windows": ("Windows", ("amd64", "x86_64")),
    "linux": ("Linux", ("x86_64", "amd64")),
    "intel_macos": ("Darwin", ("x86_64", "amd64")),
}
JQ_EXITS = {"compile-error": 3, "exit-status": 7}
SHA40 = re.compile(r"[0-9a-f]{40}")
RESOURCE_ALIAS = {
    "mixed-in-forward": "rename-replace",
    "mixed-in-reverse": "rename-replace",
    "rename-over-link": "rename-replace",
    "rename-cross-parent": "rename-replace",
}
# Windows-only contract expectations that have no Apple Silicon capture.
RESOURCE_CONTRACT_STDOUT = {
    "streams-merged": b"stdout one\nstderr one\nstdout two\n",
    "outside-file": b"open=0 errno=13\n",
    "outside-parent": b"open=0 errno=13\n",
    "outside-truncate": b"truncate=-1 errno=13\n",
    "mixed-out-forward": b"rename=-1 errno=13\n",
    "mixed-out-reverse": b"rename=-1 errno=13\n",
}
RESOURCE_CAPABILITIES = {
    "relative": ("path-resolution", "read"),
    "drive": ("path-resolution", "read"),
    "mapped": ("path-resolution", "read"),
    "unicode": ("path-resolution", "read", "unicode"),
    "missing": ("path-resolution", "open-error"),
    "streams": ("streams",),
    "streams-merged": ("streams",),
    "write": ("file-mutation", "create"),
    "denied": ("file-mutation", "truncate", "access-check"),
    "mkdir": ("file-mutation", "mkdir"),
    "mkdir-existing": ("file-mutation", "mkdir", "error"),
    "mkdir-missing-parent": ("file-mutation", "mkdir", "error"),
    "rename-replace": ("file-mutation", "rename", "replace"),
    "rename-link": ("file-mutation", "rename", "symlink"),
    "rename-over-link": ("file-mutation", "rename", "symlink", "access-check"),
    "rename-cross-parent": ("file-mutation", "rename", "relative-path"),
    "unlink": ("file-mutation", "unlink"),
    "unlink-link": ("file-mutation", "unlink", "symlink"),
    "outside-file": ("path-resolution", "symlink", "access-check"),
    "outside-parent": ("path-resolution", "symlink", "access-check"),
    "outside-truncate": ("path-resolution", "symlink", "access-check"),
    "mixed-in-forward": ("file-mutation", "rename", "path-resolution"),
    "mixed-in-reverse": ("file-mutation", "rename", "path-resolution"),
    "mixed-out-forward": ("file-mutation", "rename", "access-check"),
    "mixed-out-reverse": ("file-mutation", "rename", "access-check"),
    "jq-mapped-gap": ("path-resolution", "jq", "file-input"),
}


class Incomplete(EvidenceError):
    """Evidence is missing or cannot support a correctness claim."""


def definition_artifact(repo: Path, name: str) -> dict:
    path = artifact_path(repo, name)
    try:
        data = path.read_text(encoding="utf-8").replace("\r\n", "\n").encode("utf-8")
    except OSError as error:
        raise Incomplete(f"definition artifact is unavailable: {name}: {error}") from error
    return {"path": Path(name).as_posix(), "sha256": hashlib.sha256(data).hexdigest(),
            "size_bytes": len(data)}


def git_sha(record: dict, field: str) -> str:
    value = required_text(record, field)
    if not SHA40.fullmatch(value):
        raise EvidenceError(f"{field} must be a full lowercase Git revision")
    return value


def jq_source(repo: Path) -> str:
    workflow = repo / ".github" / "workflows" / "jq-compatibility.yml"
    try:
        lines = workflow.read_text(encoding="utf-8").splitlines()
    except OSError as error:
        raise EvidenceError(f"cannot read jq compatibility workflow: {error}") from error
    for line in lines:
        if line.strip().startswith("JQ_SOURCE_COMMIT:"):
            return line.split(":", 1)[1].strip()
    raise EvidenceError("jq compatibility workflow does not pin JQ_SOURCE_COMMIT")


def resource_reference_id(case_id: str) -> str:
    key = case_id.removeprefix("resource-")
    return f"resource-{RESOURCE_ALIAS.get(key, key)}"


def expected_entries(repo: Path, reference_arm64: Path, additional: dict | None,
                     *, hosts=HOSTS, jq_suites=jq_compat.SUITES, jq_cases=jq_compat.CASES,
                     jq_sha=jq_compat.JQ_SHA256, jq_commit: str | None = None,
                     arm64_cases=None, resource_cases=None, additional_cases=None) -> list[dict]:
    """Derive the complete expected inventory from pinned definitions."""
    commit = jq_commit or jq_source(repo)
    if arm64_cases is None:
        arm64_cases = tuple(windows_reference_replay.CASES_PORTABLE)
    if resource_cases is None:
        resource_cases = (*windows_resource_replay.READ_CASES,
                          *windows_resource_replay.MUTATION_CASES,
                          *windows_resource_replay.WINDOWS_CASES,
                          windows_resource_replay.JQ_GAP)
    if additional_cases is None:
        additional_cases = tuple(case["id"] for case in (additional or {}).get("cases", []))
    try:
        corpus = required_digest(read_object(reference_arm64 / "runtime-metadata.json"), "results_sha256")
    except (OSError, ValueError) as error:
        raise Incomplete(f"arm64 reference metadata is unavailable: {error}") from error
    entries = []
    for host in hosts:
        for case in (*jq_suites, *jq_cases):
            entries.append({"id": case, "suite": "jq", "host": host,
                            "reference_id": f"jq:{commit}:{jq_sha}:{case}",
                            "baseline_expectation": "observed", "candidate_expectation": "preserve"})
        for case in arm64_cases:
            entries.append({"id": case, "suite": "arm64_fixture", "host": host,
                            "reference_id": f"arm64:{corpus}:{case}",
                            "baseline_expectation": "observed", "candidate_expectation": "preserve"})
    for case in resource_cases:
        case_id = case if case.startswith("resource-") else f"resource-{case}"
        entries.append({"id": case_id, "suite": "windows_resource", "host": "windows",
                        "reference_id": resource_reference_id(case_id),
                        "baseline_expectation": "failed" if case == windows_resource_replay.JQ_GAP else "not_required",
                        "candidate_expectation": "pass"})
    for case in additional_cases:
        entries.append({"id": case, "suite": "additional_cli", "host": "windows",
                        "reference_id": case, "baseline_expectation": "not_required",
                        "candidate_expectation": "pass"})
    return entries


def validate_inventory(repo: Path, inventory: dict, expected: list[dict]) -> None:
    inventory = object_record(inventory, "compatibility inventory")
    if inventory.get("schema_version") != 1:
        raise EvidenceError("compatibility inventory schema_version must be 1")
    declared = inventory.get("definition_artifacts")
    if not isinstance(declared, list) or not declared:
        raise EvidenceError("compatibility inventory has no definition artifacts")
    names = set()
    for record in declared:
        record = object_record(record, "definition artifact")
        name = required_text(record, "path")
        if name in names:
            raise EvidenceError(f"duplicate definition artifact {name}")
        names.add(name)
        actual = definition_artifact(repo, name)
        if (actual["sha256"] != required_digest(record, "sha256")
                or actual["size_bytes"] != required_int(record, "size_bytes", minimum=0)):
            raise EvidenceError(f"definition artifact changed since the inventory was pinned: {name}")
    entries = inventory.get("entries")
    if not isinstance(entries, list):
        raise EvidenceError("compatibility inventory entries must be an array")
    observed = {}
    for entry in entries:
        entry = object_record(entry, "compatibility expectation")
        key = (entry.get("suite"), entry.get("host"), entry.get("id"))
        if key in observed:
            raise EvidenceError(f"duplicate inventory expectation {key}")
        observed[key] = entry
    wanted = {(entry["suite"], entry["host"], entry["id"]): entry for entry in expected}
    if set(observed) != set(wanted):
        missing = sorted(set(wanted) - set(observed))[:5]
        extra = sorted(set(observed) - set(wanted))[:5]
        raise Incomplete(f"inventory does not match pinned definitions; missing={missing} extra={extra}")
    for key, entry in wanted.items():
        if observed[key] != entry:
            raise EvidenceError(f"inventory expectation differs from pinned definition at {key}")


class Export:
    def __init__(self, root: Path):
        self.root = root
        self._cache = {}

    def add(self, source_root: Path, record: dict, category: str) -> dict:
        source = verify_artifact(source_root, record)
        relative = Path(record["path"])
        destination = artifact_path(self.root, (Path("artifacts") / category / relative).as_posix())
        key = (destination.as_posix(), record["sha256"], record["size_bytes"])
        if key in self._cache:
            return self._cache[key]
        if destination.exists():
            observed = artifact(self.root, destination)
            if observed["sha256"] != record["sha256"] or observed["size_bytes"] != record["size_bytes"]:
                raise EvidenceError(f"conflicting reproduction of {record['path']}")
        else:
            destination.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(source, destination)
        exported = artifact(self.root, destination)
        self._cache[key] = exported
        return exported

    def add_bytes(self, data: bytes, category: str, name: str) -> dict:
        destination = artifact_path(self.root, (Path("artifacts") / category / name).as_posix())
        destination.parent.mkdir(parents=True, exist_ok=True)
        destination.write_bytes(data)
        return artifact(self.root, destination)


def runner_matches(runner: str, host: str) -> bool:
    prefix, architectures = HOST_RUNNERS[host]
    return isinstance(runner, str) and runner.startswith(prefix) and any(
        architecture in runner.lower() for architecture in architectures)


def report_metadata(directory: Path, revision: str) -> dict:
    metadata = read_object(directory / "runtime-metadata.json")
    if metadata.get("schema_version") != 1 or metadata.get("runtime_ref") != revision:
        raise Incomplete(f"{directory}: runtime metadata does not match {revision}")
    digest = hashlib.sha256()
    try:
        files = sorted((item for item in directory.rglob("*")
                        if item.is_file() and item.name != "runtime-metadata.json"),
                       key=lambda item: item.relative_to(directory).as_posix())
        for item in files:
            digest.update(item.relative_to(directory).as_posix().encode("utf-8"))
            digest.update(b"\0")
            digest.update(item.read_bytes())
    except OSError as error:
        raise Incomplete(f"cannot hash report {directory}: {error}") from error
    if metadata.get("results_sha256") != digest.hexdigest():
        raise Incomplete(f"{directory}: results hash does not match runtime metadata")
    return metadata


def row(entry: dict, revision: str) -> dict:
    return {"id": entry["id"], "suite": entry["suite"], "host": entry["host"],
            "status": "unavailable", "exit_status": None, "reasons": [], "incomplete": []}


def capture_paths(root: Path, record: dict, row: dict) -> dict:
    paths = {}
    for stream in ("stdout", "stderr"):
        try:
            paths[stream] = verify_artifact(root, record.get(stream))
        except (OSError, ValueError) as error:
            row["incomplete"].append(f"{stream} capture unavailable: {error}")
    return paths


def classify(row: dict, record: dict, reference: dict, root: Path,
             *, compare_streams: bool = True, require_state: bool = False) -> None:
    captures = capture_paths(root, record, row)
    if row["incomplete"]:
        return
    if compare_streams:
        reasons = compare_captures(reference, "candidate", captures, record.get("exit_status"))
    else:
        reasons = []
        if record.get("exit_status") != reference["exit_status"]:
            reasons.append("exit status differs from reference")
    if require_state:
        state = record.get("state")
        if not isinstance(state, dict):
            row["incomplete"].append("resource state is unavailable")
            return
        reasons.extend(f"{name} state differs" for name, value in state.items()
                       if not isinstance(value, dict) or value.get("matches") is not True)
    row["exit_status"] = record.get("exit_status")
    if record.get("status") == "pass" and not reasons:
        row["status"] = "pass"
    elif record.get("status") in ("pass", "failed"):
        row["status"] = "failed"
        row["reasons"] = reasons or ["result status is not pass"]
    else:
        row["incomplete"].append("result is unavailable")


def load_jq_native(reference: Path) -> tuple[dict, dict]:
    try:
        report = jq_compat.load_report(reference)
    except (OSError, ValueError) as error:
        raise Incomplete(f"jq native reference is unavailable: {error}") from error
    if report.get("runner") != "Darwin arm64":
        raise Incomplete("jq native reference must come from Darwin arm64")
    try:
        metadata = read_object(reference / "runtime-metadata.json")
    except (OSError, ValueError) as error:
        raise Incomplete(f"jq native reference metadata is unavailable: {error}") from error
    digest = hashlib.sha256()
    try:
        for item in sorted((path for path in reference.rglob("*")
                            if path.is_file() and path.name != "runtime-metadata.json"),
                           key=lambda path: path.relative_to(reference).as_posix()):
            digest.update(item.relative_to(reference).as_posix().encode("utf-8"))
            digest.update(b"\0")
            digest.update(item.read_bytes())
    except OSError as error:
        raise Incomplete(f"cannot hash jq native reference: {error}") from error
    if metadata.get("results_sha256") != digest.hexdigest():
        raise Incomplete("jq native reference results hash does not match its metadata")
    return report, metadata


def load_jq_rows(role: str, root: Path, host: str, revision: str,
                 native_report: dict, native_root: Path, out: Export) -> dict:
    directory = root / "jq" / host
    try:
        report = jq_compat.load_report(directory)
        report_metadata(directory, revision)
    except (OSError, ValueError) as error:
        return {"__report__": f"{role} jq/{host}: {error}"}
    if not runner_matches(report.get("runner"), host):
        return {"__report__": f"{role} jq/{host}: runner {report.get('runner')!r} does not match host"}
    evidence = out.add(root, artifact(directory, directory / "results.json"), f"{role}/jq/{host}")
    rows = {}
    for name in (*jq_compat.SUITES, *jq_compat.CASES):
        expected_exit = JQ_EXITS.get(name, 0)
        native = native_report["results"].get(name)
        entry = {"id": name, "suite": "jq", "host": host}
        row = row(entry, revision)
        if (not isinstance(native, dict) or native.get("status") != "completed"
                or native.get("exit") != expected_exit):
            row["incomplete"].append("native reference did not record the expected outcome")
            rows[name] = row
            continue
        try:
            stdout = out.add(native_root, artifact(native_root, native_root / f"{name}.stdout"),
                             f"reference/jq/{host}")
            stderr = out.add(native_root, artifact(native_root, native_root / f"{name}.stderr"),
                             f"reference/jq/{host}")
        except (OSError, ValueError) as error:
            row["incomplete"].append(f"native reference capture: {error}")
            rows[name] = row
            continue
        reference = {"id": f"jq:{jq_compat.SOURCE_COMMIT}:{jq_compat.JQ_SHA256}:{name}",
                     "kind": "apple_silicon", "host_id": native_report["runner"],
                     "program_sha256": jq_compat.JQ_SHA256, "stdout": stdout,
                     "stderr": stderr, "exit_status": expected_exit,
                     "path_substitutions": []}
        try:
            verify_reference(out.root, reference)
        except (OSError, ValueError) as error:
            row["incomplete"].append(f"reference: {error}")
            rows[name] = row
            continue
        record = report["results"].get(name)
        row.update(reference=reference, evidence=evidence, args=[],
                   program=None, resource_setup="", capabilities=[])
        if not isinstance(record, dict):
            row["incomplete"].append("result row is missing")
        elif jq_compat.validate_result(record, role) is not None:
            row["incomplete"].append(jq_compat.validate_result(record, role))
        else:
            # Upstream shell suites carry host shell output, so the established
            # jq gate compares their exit status. Independent CLI cases compare
            # both streams and status byte for byte.
            classify(row, record, reference, directory,
                     compare_streams=name in jq_compat.CASES)
        rows[name] = row
    return rows


def load_arm64_rows(role: str, root: Path, host: str, revision: str,
                    native_root: Path, out: Export) -> dict:
    directory = root / "arm64_fixture" / host
    try:
        report = read_object(directory / "results.json")
        metadata = read_object(native_root / "runtime-metadata.json")
        corpus = required_digest(metadata, "results_sha256")
    except (OSError, ValueError) as error:
        return {"__report__": f"{role} arm64_fixture/{host}: {error}"}
    if report.get("schema_version") != 1 or report.get("host") != host:
        return {"__report__": f"{role} arm64_fixture/{host}: report identity is invalid"}
    if report.get("runtime_revision") != revision:
        return {"__report__": f"{role} arm64_fixture/{host}: runtime revision does not match"}
    if report.get("reference_sha256") != corpus:
        return {"__report__": f"{role} arm64_fixture/{host}: reference corpus does not match"}
    evidence = out.add(root, artifact(directory, directory / "results.json"),
                       f"{role}/arm64_fixture/{host}")
    cases = report.get("cases")
    if not isinstance(cases, dict):
        return {"__report__": f"{role} arm64_fixture/{host}: cases must be an object"}
    rows = {}
    for case, (args, stdout, stderr, status) in windows_reference_replay.CASES_PORTABLE.items():
        entry = {"id": case, "suite": "arm64_fixture", "host": host}
        row = row(entry, revision)
        binary = args[1] if args[0] == "run" else args[0]
        try:
            expected_exit = int((native_root / status).read_text()) if isinstance(status, str) else status
            program = out.add(native_root, artifact(native_root, native_root / binary),
                              f"reference/arm64/{host}")
            reference_stdout = (out.add(native_root, artifact(native_root, native_root / stdout),
                                        f"reference/arm64/{host}")
                                if stdout else out.add_bytes(b"", f"reference/arm64/{host}", f"{case}/stdout"))
            reference_stderr = (out.add(native_root, artifact(native_root, native_root / stderr),
                                        f"reference/arm64/{host}")
                                if stderr else out.add_bytes(b"", f"reference/arm64/{host}", f"{case}/stderr"))
        except (OSError, ValueError) as error:
            row["incomplete"].append(f"native reference: {error}")
            rows[case] = row
            continue
        reference = {"id": f"arm64:{corpus}:{case}", "kind": "apple_silicon",
                     "host_id": f"macos-arm64-{corpus[:12]}",
                     "program_sha256": program["sha256"], "stdout": reference_stdout,
                     "stderr": reference_stderr, "exit_status": expected_exit,
                     "path_substitutions": []}
        try:
            verify_reference(out.root, reference)
        except (OSError, ValueError) as error:
            row["incomplete"].append(f"reference: {error}")
            rows[case] = row
            continue
        record = cases.get(case)
        row.update(reference=reference, evidence=evidence, args=list(args), program=None,
                   resource_setup="",
                   capabilities=["guest-execution"] if args[0] == "run" else ["object-loading"])
        if not isinstance(record, dict):
            row["incomplete"].append("result row is missing")
        else:
            for recorded in record.get("reference_artifacts", []):
                try:
                    verify_artifact(native_root, recorded)
                except (OSError, ValueError) as error:
                    row["incomplete"].append(f"reference artifact: {error}")
            if not row["incomplete"]:
                classify(row, record, reference, directory)
        rows[case] = row
    return rows


def resource_program_records(native_root: Path, out: Export) -> dict:
    try:
        source = required_text({"source": (native_root / "fixtures" / "source-revision.txt").read_text(
            encoding="utf-8").strip()}, "source")
        if not SHA40.fullmatch(source):
            raise EvidenceError("resource fixture source revision is not a full Git SHA")
        compiler = (native_root / "fixtures" / "compiler.txt").read_text(encoding="utf-8").strip()
        required_text({"compiler": compiler}, "compiler")
    except (OSError, ValueError) as error:
        raise Incomplete(f"resource fixture build identity is unavailable: {error}") from error
    programs = {}
    for name in ("resource_read", "resource_mutation"):
        try:
            binary = out.add(native_root, artifact(native_root, native_root / "fixtures" / name),
                             "program/resource")
        except (OSError, ValueError) as error:
            raise Incomplete(f"resource fixture {name} is unavailable: {error}") from error
        programs[name] = {"id": name, "release": "windows-resource-v1",
                          "source_revision": source, "guest_binary": binary,
                          "native_windows_binary": None, "build_identity": compiler}
    return programs


def resource_reference(key: str, native_root: Path, programs: dict, out: Export,
                       jq_program: dict | None) -> tuple[dict, dict] | None:
    case_id = key if key.startswith("resource-") else f"resource-{key}"
    native_case = RESOURCE_ALIAS.get(key.removeprefix("resource-"), key.removeprefix("resource-"))
    reference_id = f"resource-{native_case}"
    if key in ("relative", "drive", "mapped", "unicode", "missing", "streams") or key in (
            "write", "denied", "mkdir", "mkdir-existing", "mkdir-missing-parent",
            "rename-replace", "rename-link", "unlink-link", "unlink"):
        program = programs["resource_read" if key in (
            "relative", "drive", "mapped", "unicode", "missing", "streams") else "resource_mutation"]
        reference_path = native_root / "references" / reference_id / "reference.json"
        try:
            source = read_object(reference_path)
            verify_reference(native_root, source)
        except (OSError, ValueError) as error:
            raise Incomplete(f"resource reference {reference_id} is unavailable: {error}") from error
        if source.get("program_sha256") != program["guest_binary"]["sha256"]:
            raise Incomplete(f"resource reference {reference_id} names a different program")
        return program, {
            "id": reference_id, "kind": "apple_silicon",
            "host_id": required_text(source, "host_id"),
            "program_sha256": source["program_sha256"],
            "stdout": out.add(native_root, source["stdout"], f"reference/resource/{reference_id}"),
            "stderr": out.add(native_root, source["stderr"], f"reference/resource/{reference_id}"),
            "exit_status": required_int(source, "exit_status"),
            "path_substitutions": source.get("path_substitutions", []),
        }
    if key in RESOURCE_CONTRACT_STDOUT:
        program = programs["resource_read" if key in ("streams-merged", "outside-file", "outside-parent")
                           else "resource_mutation"]
        stdout = out.add_bytes(RESOURCE_CONTRACT_STDOUT[key], f"reference/resource/{reference_id}", "stdout")
        stderr = out.add_bytes(b"", f"reference/resource/{reference_id}", "stderr")
        return program, {"id": reference_id, "kind": "apple_silicon",
                         "host_id": "windows-resource-contract",
                         "program_sha256": program["guest_binary"]["sha256"],
                         "stdout": stdout, "stderr": stderr, "exit_status": 0,
                         "path_substitutions": []}
    if key == windows_resource_replay.JQ_GAP:
        if jq_program is None:
            raise Incomplete("the mapped jq reference requires the ARM64 jq program")
        stdout = out.add_bytes(b"mapped\n", f"reference/resource/{reference_id}", "stdout")
        stderr = out.add_bytes(b"", f"reference/resource/{reference_id}", "stderr")
        return jq_program, {"id": reference_id, "kind": "apple_silicon",
                            "host_id": "windows-resource-contract",
                            "program_sha256": jq_compat.JQ_SHA256,
                            "stdout": stdout, "stderr": stderr, "exit_status": 0,
                            "path_substitutions": []}
    raise Incomplete(f"no resource reference rule for {key}")


def load_resource_rows(role: str, root: Path, revision: str, native_root: Path,
                       out: Export, jq_program: dict | None) -> dict:
    directory = root / "windows_resource" / "windows"
    try:
        report = read_object(directory / "results.json")
    except (OSError, ValueError) as error:
        return {"__report__": f"{role} windows_resource/windows: {error}"}
    if (report.get("schema_version") != 1 or report.get("host") != "windows"
            or report.get("runtime_revision") != revision):
        return {"__report__": f"{role} windows_resource/windows: report identity or revision does not match"}
    cases = report.get("cases")
    if not isinstance(cases, dict):
        return {"__report__": f"{role} windows_resource/windows: cases must be an object"}
    evidence = out.add(root, artifact(directory, directory / "results.json"),
                       f"{role}/windows_resource")
    programs = resource_program_records(native_root, out)
    rows = {}
    keys = (*windows_resource_replay.READ_CASES, *windows_resource_replay.MUTATION_CASES,
            *windows_resource_replay.WINDOWS_CASES, windows_resource_replay.JQ_GAP)
    for key in keys:
        case_id = key if key.startswith("resource-") else f"resource-{key}"
        entry = {"id": case_id, "suite": "windows_resource", "host": "windows"}
        row = row(entry, revision)
        native_key = key.removeprefix("resource-")
        try:
            program, reference = resource_reference(native_key, native_root, programs, out, jq_program)
        except (OSError, ValueError) as error:
            row["incomplete"].append(str(error))
            rows[case_id] = row
            continue
        try:
            verify_reference(out.root, reference)
        except (OSError, ValueError) as error:
            row["incomplete"].append(f"reference: {error}")
            rows[case_id] = row
            continue
        row.update(reference=reference, evidence=evidence, program=program, args=[],
                   resource_setup=(
                       "windows_resource_replay.scenario sets up an isolated fixture tree; "
                       "RECARVE_WINDOWS_ROOT points at its root"),
                   capabilities=list(RESOURCE_CAPABILITIES.get(native_key, ())))
        record = cases.get(case_id)
        if not isinstance(record, dict):
            row["incomplete"].append("result row is missing")
        else:
            classify(row, record, reference, directory, require_state=True)
        rows[case_id] = row
    return rows


def additional_program(native_root: Path, definition: dict, out: Export) -> dict:
    program = object_record(definition.get("program"), "additional CLI program")
    for field in ("id", "release", "build_identity"):
        required_text(program, field)
    source = git_sha(program, "source_revision")
    binary = object_record(program.get("guest_binary"), "additional CLI guest binary")
    try:
        out.add(native_root, binary, "program/additional_cli")
    except (OSError, ValueError) as error:
        raise Incomplete(f"additional CLI program is unavailable: {error}") from error
    return {"id": program["id"], "release": program["release"], "source_revision": source,
            "guest_binary": dict(binary, path=binary["path"]),
            "native_windows_binary": None, "build_identity": program["build_identity"]}


def load_additional_rows(role: str, root: Path, revision: str, definition_path: Path,
                         native_root: Path, out: Export) -> dict:
    directory = root / "additional_cli" / "windows"
    try:
        report = read_object(directory / "results.json")
        definition = read_object(definition_path)
    except (OSError, ValueError) as error:
        return {"__report__": f"{role} additional_cli/windows: {error}"}
    if (report.get("schema_version") != 1 or report.get("host") != "windows"
            or report.get("runtime_revision") != revision):
        return {"__report__": f"{role} additional_cli/windows: report identity or revision does not match"}
    if definition.get("schema_version") != 1:
        raise EvidenceError("additional CLI definition schema_version must be 1")
    try:
        program = additional_program(native_root, definition, out)
    except (OSError, ValueError) as error:
        return {"__report__": f"{role} additional_cli/windows: {error}"}
    if report.get("program_sha256") != program["guest_binary"]["sha256"]:
        return {"__report__": f"{role} additional_cli/windows: program identity does not match"}
    cases = definition.get("cases")
    if not isinstance(cases, list):
        raise EvidenceError("additional CLI cases must be an array")
    evidence = out.add(root, artifact(directory, directory / "results.json"),
                       f"{role}/additional_cli")
    rows = {}
    for case in cases:
        case = object_record(case, "additional CLI case")
        case_id = required_text(case, "id")
        entry = {"id": case_id, "suite": "additional_cli", "host": "windows"}
        row = row(entry, revision)
        row.update(program=program, args=jq_compat.text_array(case.get("args")),
                   resource_setup=required_text(case, "resource_setup"),
                   capabilities=jq_compat.text_array(case.get("capabilities")))
        try:
            reference_path = Path(required_text(case, "reference"))
            if not reference_path.is_absolute():
                reference_path = definition_path.parent / reference_path
            reference_root = native_root
            source = read_object(reference_path)
            verify_reference(reference_root, source)
            if source.get("program_sha256") != program["guest_binary"]["sha256"]:
                raise Incomplete("reference program digest differs from the pinned program")
            reference = {
                "id": required_text(source, "id"), "kind": "apple_silicon",
                "host_id": required_text(source, "host_id"),
                "program_sha256": source["program_sha256"],
                "stdout": out.add(reference_root, source["stdout"],
                                  f"reference/additional_cli/{case_id}"),
                "stderr": out.add(reference_root, source["stderr"],
                                  f"reference/additional_cli/{case_id}"),
                "exit_status": required_int(source, "exit_status"),
                "path_substitutions": source.get("path_substitutions", []),
            }
            if reference["id"] != case_id:
                raise Incomplete("reference ID differs from the case ID")
        except (OSError, ValueError) as error:
            row["incomplete"].append(str(error))
            rows[case_id] = row
            continue
        row.update(reference=reference, evidence=evidence)
        record = report.get("cases", {}).get(case_id) if isinstance(report.get("cases"), dict) else None
        if not isinstance(record, dict):
            row["incomplete"].append("result row is missing")
        else:
            classify(row, record, reference, directory)
        rows[case_id] = row
    return rows


def evaluate(entries: list[dict], baseline: dict, candidate: dict,
             revisions: tuple[str, str]) -> tuple[str, list[dict], list[str]]:
    """Classify expected rows. Baseline and candidate keys are ``(suite, host, id)``."""
    evidence = []
    reasons = []
    failed = False
    incomplete = False
    for entry in entries:
        key = (entry["suite"], entry["host"], entry["id"])
        base = baseline.get(key)
        cand = candidate.get(key)
        entry_reasons = []
        if entry["baseline_expectation"] in ("observed", "failed"):
            if base is None:
                entry_reasons.append("baseline row is missing")
            elif base["incomplete"]:
                entry_reasons.extend(f"baseline: {reason}" for reason in base["incomplete"])
            elif entry["baseline_expectation"] == "observed" and base["status"] != "pass":
                entry_reasons.append("baseline did not pass the existing case")
            elif entry["baseline_expectation"] == "failed" and base["status"] != "failed":
                entry_reasons.append("documented baseline failure was not observed")
        if cand is None:
            entry_reasons.append("candidate row is missing")
        elif cand["incomplete"]:
            entry_reasons.extend(f"candidate: {reason}" for reason in cand["incomplete"])
        elif cand["status"] != "pass":
            if entry["baseline_expectation"] == "observed" and (base is None or base["status"] != "pass"):
                entry_reasons.append("candidate could not be compared with a passing baseline")
            else:
                failed = True
                entry_reasons.extend(f"candidate: {reason}" for reason in cand["reasons"] or ["result is not pass"])
        if entry_reasons:
            incomplete = True
            reasons.extend(f"{entry['suite']}/{entry['host']}/{entry['id']}: {reason}"
                           for reason in entry_reasons)
        record = cand or base or {}
        evidence.append(dict(
            id=entry["id"], suite=entry["suite"], host=entry["host"],
            baseline_revision=revisions[0], candidate_revision=revisions[1],
            program=record.get("program"), args=record.get("args", []),
            resource_setup=record.get("resource_setup", ""),
            capabilities=record.get("capabilities", []),
            reference=record.get("reference"),
            baseline_status=(base["status"] if base else "unavailable"),
            candidate_status=(cand["status"] if cand else "unavailable"),
            baseline_evidence=(base.get("evidence") if base else None),
            candidate_evidence=(cand.get("evidence") if cand else None),
        ))
    status = "failed" if failed else "incomplete" if incomplete else "pass"
    return status, evidence, reasons


def jq_program_record(native_arm64: Path, out: Export) -> dict | None:
    binary = native_arm64 / "jq-macos-arm64"
    try:
        guest = out.add(native_arm64, artifact(native_arm64, binary), "program/jq")
    except (OSError, ValueError):
        return None
    return {"id": "jq", "release": "1.8.1", "source_revision": jq_compat.SOURCE_COMMIT,
            "guest_binary": guest, "native_windows_binary": None,
            "build_identity": "Upstream jq 1.8.1 release binary"}


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repository", type=Path, default=Path.cwd())
    parser.add_argument("--inventory", type=Path, default=Path("benchmarks/windows/compatibility-inventory.json"))
    parser.add_argument("--baseline", type=Path, required=True)
    parser.add_argument("--candidate", type=Path, required=True)
    parser.add_argument("--baseline-revision", required=True)
    parser.add_argument("--candidate-revision", required=True)
    parser.add_argument("--reference-jq", type=Path, required=True)
    parser.add_argument("--reference-arm64", type=Path, required=True)
    parser.add_argument("--reference-resources", type=Path)
    parser.add_argument("--reference-additional-cli", type=Path)
    parser.add_argument("--additional-cli", type=Path)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args(argv)

    repository = args.repository.resolve()
    output = args.output.resolve()
    if output.exists():
        parser.error(f"output path already exists: {output}")
    try:
        revision_pair = (git_sha({"v": args.baseline_revision}, "v"),
                         git_sha({"v": args.candidate_revision}, "v"))
    except EvidenceError as error:
        parser.error(str(error))
    additional_path = args.additional_cli.resolve() if args.additional_cli else None
    if additional_path and not args.reference_additional_cli:
        parser.error("--additional-cli requires --reference-additional-cli")
    output.mkdir(parents=True)
    exporter = Export(output)
    try:
        additional = read_object(additional_path) if additional_path else None
        inventory = read_object(args.inventory)
        expected = expected_entries(repository, args.reference_arm64.resolve(), additional)
        validate_inventory(repository, inventory, expected)
        native_jq, _ = load_jq_native(args.reference_jq.resolve())
        native_arm64 = args.reference_arm64.resolve()
        jq_program = jq_program_record(native_arm64, exporter)

        baseline_rows = {}
        candidate_rows = {}
        for suite, host in ((suite, host) for suite in ("jq", "arm64_fixture")
                            for host in HOSTS):
            for role, root, rows, revision in (
                    ("baseline", args.baseline.resolve(), baseline_rows, revision_pair[0]),
                    ("candidate", args.candidate.resolve(), candidate_rows, revision_pair[1])):
                if suite == "jq":
                    loaded = load_jq_rows(role, root, host, revision, native_jq,
                                          args.reference_jq.resolve(), exporter)
                else:
                    loaded = load_arm64_rows(role, root, host, revision, native_arm64,
                                             exporter)
                report = loaded.pop("__report__", None)
                for case, item in loaded.items():
                    rows[(suite, host, case)] = item
                if report:
                    rows[(suite, host, "__report__")] = {"incomplete": [report]}
        for role, root, rows, revision in (
                ("baseline", args.baseline.resolve(), baseline_rows, revision_pair[0]),
                ("candidate", args.candidate.resolve(), candidate_rows, revision_pair[1])):
            if args.reference_resources:
                loaded = load_resource_rows(role, root, revision,
                                            args.reference_resources.resolve(), exporter, jq_program)
                report = loaded.pop("__report__", None)
                for case, item in loaded.items():
                    rows[("windows_resource", "windows", case)] = item
                if report:
                    rows[("windows_resource", "windows", "__report__")] = {"incomplete": [report]}
            if additional_path:
                loaded = load_additional_rows(role, root, revision, additional_path,
                                              args.reference_additional_cli.resolve(), exporter)
                report = loaded.pop("__report__", None)
                for case, item in loaded.items():
                    rows[("additional_cli", "windows", case)] = item
                if report:
                    rows[("additional_cli", "windows", "__report__")] = {"incomplete": [report]}
        status, evidence, reasons = evaluate(expected, baseline_rows, candidate_rows,
                                             revision_pair)
        for entry in expected:
            key = (entry["suite"], entry["host"], entry["id"])
            for rows, label in ((baseline_rows, "baseline"), (candidate_rows, "candidate")):
                report = rows.get((entry["suite"], entry["host"], "__report__"))
                if report and key not in rows:
                    reasons.append(f"{entry['suite']}/{entry['host']}/{entry['id']}: "
                                   f"{label} report unavailable: {'; '.join(report['incomplete'])}")
        if reasons and status == "pass":
            status = "incomplete"
        inventory_artifact = exporter.add(repository, artifact(repository, args.inventory),
                                          "definitions")
        document = dict(schema_version=1, status=status, reasons=reasons,
                        baseline_revision=revision_pair[0], candidate_revision=revision_pair[1],
                        inventory=inventory_artifact, compatibility_inventory=inventory_artifact,
                        compatibility_evidence=evidence, reproduction=sys.argv)
        (output / "evidence.json").write_text(json.dumps(document, indent=2) + "\n",
                                              encoding="utf-8", newline="\n")
        print(f"compatibility evidence: {status}; {len(evidence)} cases; {len(reasons)} issues")
        return 0 if status == "pass" else 1
    except (EvidenceError, OSError, ValueError) as error:
        document = dict(schema_version=1, status="incomplete", reasons=[str(error)],
                        baseline_revision=args.baseline_revision,
                        candidate_revision=args.candidate_revision,
                        inventory=None, compatibility_inventory=None,
                        compatibility_evidence=[], reproduction=sys.argv)
        (output / "evidence.json").write_text(json.dumps(document, indent=2) + "\n",
                                              encoding="utf-8", newline="\n")
        print(f"compatibility evidence: incomplete; {error}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
