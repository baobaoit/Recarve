"""Trace translation activity for a pinned Windows compute workload."""

import argparse
from collections import Counter
import csv
import hashlib
from pathlib import Path
import subprocess
import sys

from windows_benchmark import (
    host_identity, load_manifest, prepare_cases, revision, run_sample, sample_passes, write_json,
)
from windows_evidence import EvidenceError, artifact, read_object, required_digest


def trace_summary(path):
    translations = Counter()
    flushes = 0
    pressure = 0
    highest_usage = 0
    capacities = set()
    with path.open(encoding="ascii", newline="") as file:
        for event, pc, flags, cflags, usage, capacity, _ in csv.reader(file):
            usage, capacity = int(usage), int(capacity)
            if not 0 <= usage <= capacity or capacity <= 0:
                raise EvidenceError(f"{path}: invalid translation buffer observation")
            highest_usage = max(highest_usage, usage)
            capacities.add(capacity)
            if event == "translate":
                translations[pc, flags, cflags] += 1
            elif event == "flush":
                flushes += 1
            elif event == "pressure":
                pressure += 1
            else:
                raise EvidenceError(f"{path}: unrecognized translation event")
    if not translations or len(capacities) != 1:
        raise EvidenceError(f"{path}: missing translations or inconsistent buffer capacity")
    return dict(translation_count=sum(translations.values()), distinct_block_keys=len(translations),
                repeated_translations=sum(translations.values()) - len(translations),
                flushes=flushes, capacity_pressure_flushes=pressure,
                capacity_bytes=capacities.pop(), peak_bytes_used=highest_usage)


def run(args):
    manifest, all_cases = load_manifest(args.manifest, "frozen")
    cases = {key: case for key, case in all_cases.items() if case["category"] == "compute"}
    prepared, _ = prepare_cases(cases, args.inputs, args.assets)
    exe = args.binary.resolve()
    metadata = read_object(exe.parent / "metadata.json")
    source = revision(metadata, "source_sha")
    patch = Path("benchmarks/windows/tcg-diagnostics.patch")
    patch_sha256 = hashlib.sha256(patch.read_text(encoding="utf-8").encode("utf-8")).hexdigest()
    if (metadata.get("target_triple") != "x86_64-pc-windows-msvc"
            or metadata.get("build_command") != ["cargo", "build", "--release", "--locked"]
            or required_digest(metadata, "binary_sha256") != artifact(exe.parent, exe)["sha256"]
            or required_digest(metadata, "diagnostic_patch_sha256") != patch_sha256):
        raise EvidenceError("diagnostic build does not match the pinned Windows executable and patch")
    lockfile = subprocess.check_output(["git", "show", f"{source}:Cargo.lock"])
    if hashlib.sha256(lockfile).hexdigest() != required_digest(metadata, "lockfile_sha256"):
        raise EvidenceError("diagnostic build lockfile differs from its recorded revision")
    host = host_identity(cases, args.inputs)
    output = args.output.resolve()
    output.mkdir(parents=True, exist_ok=False)
    rows = []
    report = dict(schema_version=1, manifest_id=manifest["manifest_id"], runtime_revision=source,
                  host=host, diagnostic_build=metadata, status="incomplete", cases=rows)
    for index, (key, case) in enumerate(cases.items()):
        cwd, stdin, env, timeout, limit, guest, native = prepared[key]
        trace = output / f"{key}.csv"
        invocation = (cwd, stdin, dict(env, RECARVE_TCG_TRACE=str(trace)), timeout, limit, guest, native)
        sample = run_sample(output, key, case, invocation, {"control": exe},
                            "control", "diagnostic", 0, index, host["clock_resolution_ns"])
        row = dict(case_id=key, instruction_limit=limit, correctness=sample["correctness"],
                   sample=sample, trace=None, summary=None, error=None)
        if trace.is_file():
            row["trace"] = artifact(output, trace)
        if not sample_passes(sample):
            row["error"] = sample.get("reason") or "compute reference did not match"
        else:
            try:
                row["summary"] = trace_summary(trace)
            except (OSError, ValueError) as error:
                row["error"] = str(error)
        rows.append(row)
        write_json(output / "compute.json", report)
    report["status"] = "failed" if any(row["error"] for row in rows) else "complete"
    write_json(output / "compute.json", report)
    return int(report["status"] != "complete")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for option in ("manifest", "inputs", "assets", "binary", "output"):
        parser.add_argument(f"--{option}", type=Path, required=True)
    try:
        sys.exit(run(parser.parse_args()))
    except (OSError, KeyError, ValueError, subprocess.SubprocessError) as error:
        parser.exit(1, f"{error}\n")
