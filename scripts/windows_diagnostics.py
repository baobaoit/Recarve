"""Collect resource operation costs with the instrumented Windows build."""

import argparse
import hashlib
from pathlib import Path
import subprocess
import sys

from windows_benchmark import (
    host_identity, load_manifest, prepare_cases, revision, run_sample, sample_passes, utc_now, write_json,
)
from windows_evidence import (
    EvidenceError, artifact, freeze_targets, read_diagnostic_capture, read_object, required_digest,
)


def get_build(binary, baseline):
    metadata = read_object(binary.parent / "metadata.json")
    instrumented = revision(metadata, "source_sha")
    if metadata.get("build_command") != ["cargo", "build", "--release", "--locked",
                                        "--features", "runtime-diagnostics"]:
        raise EvidenceError("the runtime-diagnostics release build is required")
    if (metadata.get("target_triple") != "x86_64-pc-windows-msvc"
            or artifact(binary.parent, binary)["sha256"] != required_digest(metadata, "binary_sha256")):
        raise EvidenceError("diagnostic executable identity does not match")
    subprocess.run(["git", "merge-base", "--is-ancestor", baseline, instrumented], check=True)
    for source in (baseline, instrumented):
        lockfile = subprocess.check_output(["git", "show", f"{source}:Cargo.lock"])
        vendor_tree = subprocess.check_output(
            ["git", "rev-parse", f"{source}:vendor/unicorn-engine-sys-2.1.5"], text=True,
        ).strip()
        if (hashlib.sha256(lockfile).hexdigest() != required_digest(metadata, "lockfile_sha256")
                or vendor_tree != metadata["unicorn_source"]["vendor_tree_oid"]):
            raise EvidenceError("diagnostic build and baseline dependencies differ")
    return metadata


def collect(args):
    manifest, cases = load_manifest(args.manifest, "frozen")
    prepared, _ = prepare_cases(cases, args.inputs, args.assets)
    baseline = manifest["baseline_revision"]
    binary = args.binary.resolve()
    build = get_build(binary, baseline)
    host = host_identity(cases, args.inputs)
    case_ids = [key for key, case in cases.items() if case["category"] in ("processing", "allocation")]
    output = args.output.resolve()
    output.mkdir(parents=True, exist_ok=False)
    operations = output / "operations.json"
    attempts = []
    report = dict(schema_version=1, manifest_id=manifest["manifest_id"],
                  baseline_revision=baseline, diagnostic_build=build, host=host,
                  invocations=attempts, diagnostic_only=True, status="incomplete")
    write_json(operations, report)
    for key in case_ids:
        cwd, stdin, env, timeout, instructions, guest, native = prepared[key]
        for index in range(args.invocations):
            path = output / "captures" / key / f"diagnostic-{index}.json"
            modifier = dict(env, RECARVE_DIAGNOSTICS_FILE=str(path),
                            RECARVE_DIAGNOSTICS_CASE=key, RECARVE_DIAGNOSTICS_REVISION=baseline)
            invocation = (cwd, stdin, modifier, timeout, instructions, guest, native)
            sample = run_sample(output, key, cases[key], invocation, {"control": binary},
                                "control", "diagnostic", index, len(attempts), host["clock_resolution_ns"])
            record = dict(sample=sample, operations=None, error=None)
            attempts.append(record)
            try:
                if not sample_passes(sample):
                    raise EvidenceError(sample.get("reason") or "invalid diagnostic invocation")
                case, _, _ = read_diagnostic_capture(path, baseline)
                if case != key:
                    raise EvidenceError("diagnostic case identity differs from invocation")
                record["operations"] = artifact(output, path)
            except EvidenceError as error:
                record["error"] = str(error)
            write_json(operations, report)
    if any(record["error"] for record in attempts):
        report["status"] = "failed"
        write_json(operations, report)
        return 1
    targets = freeze_targets(output, manifest, [record["operations"] for record in attempts], utc_now())
    write_json(output / "performance-targets.json", targets)
    report["status"] = "complete"
    write_json(operations, report)
    return 0


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for option in ("manifest", "inputs", "assets", "binary", "output"):
        parser.add_argument(f"--{option}", required=True, type=Path)
    parser.add_argument("--invocations", default=3, type=int)
    args = parser.parse_args()
    if args.invocations < 1:
        parser.error("--invocations must be positive")
    try:
        return collect(args)
    except (OSError, ValueError, KeyError, TypeError, subprocess.SubprocessError) as error:
        parser.exit(1, f"{error}\n")


if __name__ == "__main__":
    sys.exit(main())
