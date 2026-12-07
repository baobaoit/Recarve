"""Calibrate, freeze and measure the Windows runtime suite."""

import argparse
from datetime import datetime, timezone
import hashlib
import json
import math
import os
from pathlib import Path
import platform
import re
import shutil
import subprocess
import sys
import time

from benchmark_process import run_windows
from windows_evidence import (
    EvidenceError, artifact, artifact_path, compare_captures, object_record,
    read_object, required_digest, required_int, required_text, verify_artifact, verify_reference,
)

METRIC = "peak_committed_process_bytes"
BOUNDARY = "Windows adapter setup, process creation, execution, exit and teardown"


def utc_now():
    return datetime.now(timezone.utc).isoformat()


def write_json(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(f".{path.name}.{os.getpid()}.tmp")
    temporary.write_text(json.dumps(value, indent=2) + "\n", encoding="utf-8", newline="\n")
    # A Windows reader can briefly hold the existing report without delete sharing.
    for attempt in range(6):
        try:
            temporary.replace(path)
            return
        except PermissionError as error:
            if attempt == 5 or getattr(error, "winerror", None) not in (5, 32):
                raise
            time.sleep(0.05 * (attempt + 1))


def manifest_id(manifest):
    data = {key: value for key, value in manifest.items() if key != "manifest_id"}
    return hashlib.sha256(json.dumps(data, sort_keys=True, separators=(",", ":"),
                                     ensure_ascii=False).encode("utf-8")).hexdigest()


def revision(record, name):
    value = required_text(record, name)
    if not re.fullmatch(r"[0-9a-f]{40}", value):
        raise EvidenceError(f"{name} must be a full Git revision")
    return value


def array(record, name):
    value = record.get(name)
    if not isinstance(value, list):
        raise EvidenceError(f"{name} must be an array")
    return value


def text_array(values):
    if not isinstance(values, list) or any(not isinstance(value, str) for value in values):
        raise EvidenceError("expected an array of strings")
    return values


def cases_by_id(cases, field):
    index = {}
    for case in cases:
        case = object_record(case, "case")
        key = required_text(case, field)
        if not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_-]*", key) or key in index:
            raise EvidenceError(f"invalid or duplicate case ID: {key}")
        index[key] = case
    return index


def verify_suite_coverage(cases):
    jq = [case for case in cases.values() if case["program"]["id"] == "jq"
          and case["program"]["release"] == "1.8.1"
          and case.get("native_jq_args") is not None]
    processing = [case for case in jq if case["category"] == "processing"]
    allocations = {case["program"]["id"] for case in cases.values()
                   if case["category"] == "allocation"}
    if (not any(case["category"] == "startup" for case in jq)
            or not any(case["stdin"] is not None for case in processing)
            or not any(case["input_files"] and case["stdin"] is None for case in processing)
            or len(allocations) < 2
            or not any(case["category"] == "compute" for case in cases.values())):
        raise EvidenceError("suite requires jq startup, stdin and file cases, two allocation programs and compute")


def load_manifest(path, state):
    doc = read_object(path)
    if required_int(doc, "schema_version") != 1 or doc.get("state") != state:
        raise EvidenceError(f"expected a version 1 {state} manifest")
    revision(doc, "baseline_revision")
    policy = object_record(doc.get("sample_policy"), "sample policy")
    required_int(policy, "warmups_per_role", 3)
    required_int(policy, "samples_per_role", 10)
    index = cases_by_id(array(doc, "cases"), "id")
    if not index:
        raise EvidenceError("no benchmark cases")
    verify_suite_coverage(index)
    if state == "frozen" and (doc.get("manifest_id") != manifest_id(doc)
                              or not array(doc, "calibration_evidence")):
        raise EvidenceError("frozen manifest identity or calibration evidence is invalid")
    if state == "frozen":
        for record in doc["calibration_evidence"]:
            verify_artifact(path.parent, record)
    return doc, index


def read_build(binary, role, pinned=None):
    meta = read_object(binary.parent / "metadata.json")
    sha = revision(meta, "source_revision")
    if (meta.get("role") != role or (pinned is not None and sha != pinned)
            or required_digest(meta, "binary_sha256") != artifact(binary.parent, binary)["sha256"]):
        raise EvidenceError(f"{role} build identity mismatch")
    lockfile = subprocess.check_output(["git", "show", f"{sha}:Cargo.lock"])
    tree = subprocess.check_output(["git", "rev-parse", f"{sha}:vendor/unicorn-engine-sys-2.1.5"],
                                   text=True).strip()
    if (hashlib.sha256(lockfile).hexdigest() != required_digest(meta, "lockfile_sha256")
            or tree != revision(meta, "unicorn_vendor_tree")):
        raise EvidenceError("lockfile or Unicorn vendor identity mismatch")
    toolchain = object_record(meta.get("toolchain"), "toolchain")
    for key in ("rust", "compiler", "cmake", "libclang"):
        required_text(toolchain, key)
    if "runtime-diagnostics" in required_text(meta, "build_command"):
        raise EvidenceError("diagnostic builds cannot be used for acceptance timing")
    return meta


def environment(extra):
    # Windows creates the child directly, outside a shell. Record the minimal
    # OS configuration it needs, plus the exact explicit case settings.
    inherited = {key: os.environ[key] for key in ("SystemRoot", "WINDIR", "TEMP", "TMP")
                 if key in os.environ}
    inherited.update(extra)
    return inherited


def host_identity(cases, inputs):
    operating_system = platform.system()
    architecture = platform.machine()
    if operating_system != "Windows" or architecture.lower() not in ("amd64", "x86_64"):
        raise EvidenceError("Windows x86_64 required for measurement")
    import ctypes
    memory_kib = ctypes.c_uint64()
    if not ctypes.windll.kernel32.GetPhysicallyInstalledSystemMemory(ctypes.byref(memory_kib)):
        raise EvidenceError("could not determine installed Windows memory")
    settings = {"cwd_root": str(inputs.resolve())}
    for key, case in cases.items():
        settings.update({f"{key}:{name}": value for name, value in environment(case["env"]).items()})
    return {
        "id": platform.node(), "platform": operating_system, "architecture": architecture,
        "os_build": platform.version(), "cpu": os.environ.get("PROCESSOR_IDENTIFIER") or platform.processor(),
        "logical_cpus": os.cpu_count(), "ram_bytes": memory_kib.value * 1024,
        "environment": settings, "conditions": (
            "Prepared inputs and binaries; first invocation observed; caches not flushed; "
            + os.environ.get("RECARVE_BENCHMARK_CONDITIONS", "power mode not recorded")
        ),
        "clock_resolution_ns": max(1, math.ceil(time.get_clock_info("perf_counter").resolution * 1e9)),
    }


def prepare_cases(cases, inputs, assets):
    prepared = {}
    native_build = None
    for key, case in cases.items():
        category = required_text(case, "category")
        if category not in ("startup", "processing", "allocation", "compute"):
            raise EvidenceError(f"{key}: invalid category")
        if category != "startup":
            work = object_record(case.get("work"), "work")
            required_int(work, "units", 1)
            required_text(work, "unit")
        elif case.get("work") is not None:
            raise EvidenceError(f"{key}: startup must not claim throughput")
        program = object_record(case.get("program"), "program")
        revision(program, "source_revision")
        for field in ("id", "release", "build_identity"):
            required_text(program, field)
        guest = verify_artifact(assets, program.get("guest_binary"))
        reference = case.get("reference")
        verify_reference(assets, reference)
        cwd = inputs.resolve() if case.get("cwd") == "." else artifact_path(inputs, required_text(case, "cwd"))
        if not cwd.is_dir():
            raise EvidenceError(f"{key}: missing working directory {cwd}")
        stdin = verify_artifact(inputs, case["stdin"]) if case.get("stdin") is not None else None
        for entry in array(case, "input_files"):
            verify_artifact(inputs, entry)
        env = object_record(case.get("env"), "environment")
        blocked = {"RECARVE_INSTRUCTION_LIMIT", "RECARVE_BRIDGE_PROFILE", "RECARVE_TCG_TRACE"}
        if any(not isinstance(value, str) or name.upper() in blocked
               or name.upper().startswith("RECARVE_DIAGNOSTICS_") or "=" in name or not name
               for name, value in env.items()):
            raise EvidenceError(f"{key}: invalid case environment")
        if case.get("output_mode") != "file":
            raise EvidenceError(f"{key}: file-backed output required")
        args = text_array(case.get("args"))
        timeout = required_int(case, "timeout_seconds", 1)
        instructions = required_int(case, "instruction_limit", 1)
        native = None
        if case.get("native_jq_args") is not None:
            native_path = verify_artifact(assets, program.get("native_windows_binary"))
            native = [str(native_path), *text_array(case["native_jq_args"])]
            identity = {"role": "native_jq", "source_revision": program["source_revision"],
                        "binary_sha256": program["native_windows_binary"]["sha256"],
                        "lockfile_sha256": None, "unicorn_vendor_tree": None,
                        "toolchain": {"release": program["release"]}, "build_command": None}
            if native_build is not None and identity != native_build:
                raise EvidenceError("different native jq builds in one suite")
            native_build = identity
        expected_binary = (program["native_windows_binary"]["sha256"]
                           if reference["kind"] == "native_windows_jq" and native else
                           program["guest_binary"]["sha256"] if reference["kind"] == "apple_silicon" else None)
        if reference["program_sha256"] != expected_binary:
            raise EvidenceError(f"{key}: reference program mismatch")
        prepared[key] = (cwd, stdin, env, timeout, instructions, [str(guest), *args], native)
    return prepared, native_build


def rounds(roles, batch, count):
    if batch not in ("A", "B"):
        raise EvidenceError("batch must be A or B")
    roles = tuple(roles)
    for index in range(count):
        shift = index // 2 % len(roles) if len(roles) == 3 else 0
        order = roles[shift:] + roles[:shift]
        yield order[::-1] if bool(index % 2) != (batch == "B") else order


def run_sample(report, key, case, prepared, binaries, role, phase, round_index, sequence, resolution):
    cwd, stdin, extra, timeout, instructions, guest, native = prepared
    command = native if role == "native_jq" else [str(binaries[role]), "run", *guest]
    env = environment(extra)
    if role != "native_jq":
        env["RECARVE_INSTRUCTION_LIMIT"] = str(instructions)
    folder = report / "captures" / key
    out, err = (folder / f"{sequence}-{role}.{suffix}" for suffix in ("stdout", "stderr"))
    record = {"case_id": key, "role": role, "phase": phase, "round": round_index,
              "sequence": sequence, "execution": "collector_error", "correctness": "unavailable",
              "duration_ns": None, "peak_memory_bytes": None, "exit_status": None,
              "stdout": None, "stderr": None, "reason": None}
    try:
        result = run_windows(command, cwd=cwd, env=env, stdin_path=stdin, stdout_path=out,
                             stderr_path=err, timeout_seconds=timeout)
        state = {"completed": "exited", "timeout": "timeout", "launch_error": "launch_error"}[result.status]
        if (role != "native_jq" and state == "exited" and result.exit_status != 0
                and err.is_file() and b"instruction limit" in err.read_bytes()):
            state = "instruction_limit"
        valid_time = result.duration_ns > resolution
        valid_memory = result.memory_metric == METRIC and bool(result.peak_memory_bytes)
        record.update(execution=state, duration_ns=result.duration_ns if valid_time else None,
                      peak_memory_bytes=result.peak_memory_bytes if valid_memory else None,
                      exit_status=result.exit_status)
        reasons = []
        if state != "exited":
            reasons.append(state)
        if result.error or not valid_time or not valid_memory:
            reasons.append(result.error or "unusable timing or peak commit")
        if state == "exited":
            mismatches = compare_captures(case["reference"], role, {"stdout": out, "stderr": err},
                                          result.exit_status)
            record["correctness"] = "failed" if mismatches else "pass"
            reasons.extend(mismatches)
        record["reason"] = "; ".join(reasons) or None
    except (OSError, ValueError) as error:
        record["reason"] = str(error)
    for channel, path in (("stdout", out), ("stderr", err)):
        if path.is_file():
            record[channel] = artifact(report, path)
    return record


def sample_passes(row):
    return (
        row.get("execution") == "exited" and row.get("correctness") == "pass"
        and not row.get("reason") and all(
            type(row.get(key)) is int and row[key] > 0 for key in ("duration_ns", "peak_memory_bytes")
        )
        and all(row.get(key) is not None for key in ("exit_status", "stdout", "stderr"))
    )


def prepare(args, state):
    manifest, cases = load_manifest(args.manifest, state)
    prepared, native = prepare_cases(cases, args.inputs, args.assets)
    kind = getattr(args, "kind", "baseline")
    control = args.control.resolve()
    builds = [read_build(control, "control", None if kind == "isolated" else manifest["baseline_revision"])]
    binaries = {"control": control}
    candidate = getattr(args, "candidate", None)
    if (kind != "baseline") != (candidate is not None):
        raise EvidenceError("only isolated and integrated collections require a candidate")
    if candidate:
        candidate = candidate.resolve()
        builds.append(read_build(candidate, "candidate"))
        if builds[-1]["source_revision"] == builds[0]["source_revision"]:
            raise EvidenceError("candidate and control must have distinct revisions")
        binaries["candidate"] = candidate
    if native:
        builds.append(native)
    host = host_identity(cases, args.inputs)
    args.output.mkdir(parents=True, exist_ok=False)
    return manifest, cases, prepared, builds, binaries, host


def calibrate(args):
    _, cases, prepared, builds, binaries, host = prepare(args, "draft")
    payload = {
        "schema_version": 1, "draft_sha256": hashlib.sha256(args.manifest.read_bytes()).hexdigest(),
        "host": host, "builds": builds, "status": "incomplete", "cases": [],
    }
    output = args.output / "calibration.json"
    for key, case in cases.items():
        roles = (*binaries, "native_jq") if prepared[key][-1] else tuple(binaries)
        samples = [run_sample(args.output, key, case, prepared[key], binaries, role, "initial", 0,
                              index, host["clock_resolution_ns"]) for index, role in enumerate(roles)]
        failures = [row["reason"] or "unusable observation" for row in samples if not sample_passes(row)]
        payload["cases"].append({"case_id": key, "samples": samples, "reasons": failures,
                                 "status": "pass" if not failures else "failed"})
        write_json(output, payload)
    payload["status"] = "pass" if all(row["status"] == "pass" for row in payload["cases"]) else "failed"
    write_json(output, payload)
    return int(payload["status"] != "pass")


def freeze(args):
    doc, cases = load_manifest(args.manifest, "draft")
    report_path = args.calibration / "calibration.json"
    report = read_object(report_path)
    if (report.get("status") != "pass" or required_int(report, "schema_version") != 1
            or report.get("draft_sha256") != hashlib.sha256(args.manifest.read_bytes()).hexdigest()):
        raise EvidenceError("calibration does not pass for the exact draft")
    rig = object_record(report.get("host"), "calibration host")
    if rig.get("platform") != "Windows" or str(rig.get("architecture")).lower() not in ("amd64", "x86_64"):
        raise EvidenceError("calibration must be from Windows x86_64")
    builds = cases_by_id(array(report, "builds"), "role")
    if builds.get("control", {}).get("source_revision") != doc["baseline_revision"]:
        raise EvidenceError("calibration control revision mismatch")
    evidence = cases_by_id(array(report, "cases"), "case_id")
    if evidence.keys() != cases.keys():
        raise EvidenceError("calibration cases differ from the draft")
    records = [artifact(args.calibration, report_path)]
    for key, case in cases.items():
        row = evidence[key]
        samples = array(row, "samples")
        required = {"control"}
        if case.get("native_jq_args") is not None:
            required.add("native_jq")
            native = case["program"]["native_windows_binary"]
            if builds.get("native_jq", {}).get("binary_sha256") != native["sha256"]:
                raise EvidenceError(f"{key}: native jq identity mismatch")
        if row.get("status") != "pass" or {sample.get("role") for sample in samples} != required:
            raise EvidenceError(f"{key}: missing or failed calibration")
        for sample in samples:
            if sample.get("case_id") != key or not sample_passes(sample):
                raise EvidenceError(f"{key}: invalid calibration observation")
            captures = {channel: verify_artifact(args.calibration, sample[channel])
                        for channel in ("stdout", "stderr")}
            if compare_captures(case["reference"], sample["role"], captures, sample["exit_status"]):
                raise EvidenceError(f"{key}: calibration captures differ from frozen intent")
            records.extend(sample[channel] for channel in captures)
    if args.output.exists():
        raise EvidenceError("refusing to overwrite a frozen manifest")
    evidence_folder = args.output.parent / f"{args.output.stem}.calibration"
    evidence_folder.mkdir(parents=True, exist_ok=False)
    usable = []
    for record in records:
        source = verify_artifact(args.calibration, record)
        destination = artifact_path(evidence_folder, record["path"])
        destination.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(source, destination)
        usable.append(artifact(args.output.parent, destination))
    doc.update(state="frozen", calibration_evidence=usable)
    doc["manifest_id"] = manifest_id(doc)
    write_json(args.output, doc)
    return 0


def collect(args):
    manifest, cases, prepared, builds, binaries, host = prepare(args, "frozen")
    policy = manifest["sample_policy"]
    payload = {"schema_version": 1, "manifest_id": manifest["manifest_id"],
               "attempt_id": args.attempt, "batch": args.batch, "kind": args.kind,
               "created_at": utc_now(), "host": host, "builds": builds, "timing_boundary": BOUNDARY,
               "memory_metric": METRIC, "samples": [], "reproduction": sys.argv, "status": "incomplete"}
    output = args.output / "batch.json"
    write_json(output, payload)
    for key, case in cases.items():
        roles = (*binaries, "native_jq") if prepared[key][-1] else tuple(binaries)
        for phase, count in (("initial", 1), ("warmup", policy["warmups_per_role"]),
                             ("measured", policy["samples_per_role"])):
            for index, order in enumerate(rounds(roles, args.batch, count)):
                for role in order:
                    payload["samples"].append(run_sample(
                        args.output, key, case, prepared[key], binaries, role, phase, index,
                        len(payload["samples"]), host["clock_resolution_ns"],
                    ))
                    write_json(output, payload)
    payload["status"] = "complete" if all(sample_passes(row) for row in payload["samples"]) else "failed"
    write_json(output, payload)
    return int(payload["status"] != "complete")


def main():
    from windows_benchmark_summary import summarize
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    for name, entry in (("calibrate", calibrate), ("freeze", freeze),
                        ("collect", collect), ("summarize", summarize)):
        command = sub.add_parser(name)
        command.add_argument("--manifest", required=True, type=Path)
        command.add_argument("--output", required=True, type=Path)
        command.set_defaults(entry=entry)
        if name in ("calibrate", "collect"):
            for argument in ("inputs", "assets", "control"):
                command.add_argument(f"--{argument}", required=True, type=Path)
        if name == "freeze":
            command.add_argument("--calibration", required=True, type=Path)
        if name == "collect":
            command.add_argument("--kind", required=True, choices=("baseline", "isolated", "integrated"))
            command.add_argument("--candidate", type=Path)
            command.add_argument("--attempt", required=True)
            command.add_argument("--batch", required=True, choices=("A", "B"))
        if name == "summarize":
            command.add_argument("--batch-a", required=True, type=Path)
            command.add_argument("--batch-b", required=True, type=Path)
            command.add_argument("--evidence", type=Path)
            command.add_argument("--trial")
    args = parser.parse_args()
    try:
        return args.entry(args)
    except (OSError, ValueError, KeyError, TypeError, subprocess.SubprocessError) as error:
        parser.exit(1, f"{error}\n")


if __name__ == "__main__":
    sys.exit(main())
