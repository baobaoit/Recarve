"""Reproducible calibration and performance measurement for jq through Recarve."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import platform
from pathlib import Path
import re
import subprocess
import sys


def add_path(parser: argparse.ArgumentParser, name: str, *, required: bool = True, action: str | None = None) -> None:
    if action:
        parser.add_argument(name, required=required, action=action, type=Path)
    else:
        parser.add_argument(name, required=required, type=Path)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    subparsers = parser.add_subparsers(dest="operation", required=True)

    calibrate = subparsers.add_parser("calibrate", help="measure native and immutable baseline against draft cases")
    add_path(calibrate, "--manifest")
    add_path(calibrate, "--inputs")
    add_path(calibrate, "--native")
    add_path(calibrate, "--baseline")
    add_path(calibrate, "--guest")
    add_path(calibrate, "--report")

    freeze = subparsers.add_parser("freeze", help="validate three-host calibration and freeze a manifest")
    add_path(freeze, "--manifest")
    add_path(freeze, "--calibration", action="append")
    add_path(freeze, "--output")

    collect = subparsers.add_parser("collect", help="collect one complete paired acceptance batch")
    add_path(collect, "--manifest")
    add_path(collect, "--inputs")
    add_path(collect, "--native")
    add_path(collect, "--baseline")
    add_path(collect, "--candidate")
    add_path(collect, "--guest")
    collect.add_argument("--batch", choices=("A", "B"), required=True)
    add_path(collect, "--report")

    summarize = subparsers.add_parser("summarize", help="validate complete evidence and evaluate acceptance")
    add_path(summarize, "--manifest")
    add_path(summarize, "--report", action="append")
    add_path(summarize, "--compatibility")
    add_path(summarize, "--output")
    return parser


def canonical_manifest_bytes(manifest: dict) -> bytes:
    """Return the canonical UTF-8 representation used for manifest identity."""
    value = dict(manifest)
    value.pop("manifest_id", None)
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")


def manifest_id(manifest: dict) -> str:
    return hashlib.sha256(canonical_manifest_bytes(manifest)).hexdigest()


def validate_manifest(manifest: object, *, require_frozen: bool = False) -> list[str]:
    """Validate required schema fields and fixed workload coverage."""
    errors: list[str] = []
    if not isinstance(manifest, dict):
        return ["manifest root must be an object"]
    required = (
        "schema_version", "state", "manifest_id", "jq_version", "generator_revision",
        "generator_sha256", "asset_records", "toolchain_selection", "environment_allowlist",
        "sample_policy", "workload_cases", "baseline_runtime", "calibration_evidence_references",
    )
    for field in required:
        if field not in manifest:
            errors.append(f"missing required field: {field}")
    if manifest.get("schema_version") != 1:
        errors.append("unsupported schema_version; expected 1")
    if manifest.get("state") not in ("draft", "calibrated", "frozen"):
        errors.append("state must be draft, calibrated, or frozen")
    if require_frozen and manifest.get("state") != "frozen":
        errors.append("acceptance requires a frozen manifest")
    if not isinstance(manifest.get("jq_version"), str) or not manifest.get("jq_version"):
        errors.append("jq_version must be a non-empty string")
    for field in ("generator_sha256",):
        value = manifest.get(field)
        if not isinstance(value, str) or len(value) != 64 or any(c not in "0123456789abcdef" for c in value):
            errors.append(f"{field} must be a lowercase SHA-256 digest")
    policy = manifest.get("sample_policy")
    if not isinstance(policy, dict) or any(not isinstance(policy.get(k), int) or policy[k] < n for k, n in (("initial", 1), ("warmup", 3), ("measured", 10))):
        errors.append("sample_policy must include initial>=1, warmup>=3, measured>=10")
    assets = manifest.get("asset_records")
    if not isinstance(assets, dict) or not {"guest", "linux-native", "windows-native", "intel-macos-native"}.issubset(assets):
        errors.append("asset_records must pin guest and all three native jq assets")
    elif any(not isinstance(v, dict) or not isinstance(v.get("sha256"), str) or len(v["sha256"]) != 64 for v in assets.values()):
        errors.append("every asset record must contain a SHA-256 digest")
    baseline = manifest.get("baseline_runtime")
    if not isinstance(baseline, dict) or not isinstance(baseline.get("revision"), str) or len(baseline["revision"]) != 40:
        errors.append("baseline_runtime must pin a full 40-character source revision")
    cases = manifest.get("workload_cases")
    if not isinstance(cases, list):
        errors.append("workload_cases must be an array")
        cases = []
    identifiers: set[str] = set()
    coverage: set[tuple[str, str]] = set()
    for index, case in enumerate(cases):
        prefix = f"workload_cases[{index}]"
        if not isinstance(case, dict):
            errors.append(f"{prefix} must be an object")
            continue
        case_id = case.get("case_id")
        if not isinstance(case_id, str) or not case_id or case_id in identifiers:
            errors.append(f"{prefix}.case_id must be unique and non-empty")
        identifiers.add(case_id if isinstance(case_id, str) else "")
        category, size = case.get("category"), case.get("size_class")
        if category not in ("startup", "filter", "aggregate", "sort", "string", "regex", "stream"):
            errors.append(f"{prefix}.category is unsupported")
        if size not in ("startup", "small", "large"):
            errors.append(f"{prefix}.size_class is unsupported")
        coverage.add((category, size))
        if not isinstance(case.get("jq_args"), list) or not all(isinstance(arg, str) for arg in case["jq_args"]):
            errors.append(f"{prefix}.jq_args must be an array of strings")
        rel = case.get("input_path")
        if not isinstance(rel, str) or Path(rel).is_absolute() or ".." in Path(rel).parts:
            errors.append(f"{prefix}.input_path must be a safe relative path")
        digest = case.get("input_sha256")
        if not isinstance(digest, str) or len(digest) != 64:
            errors.append(f"{prefix}.input_sha256 must be a SHA-256 digest")
        if not isinstance(case.get("input_bytes"), int) or case["input_bytes"] < 0:
            errors.append(f"{prefix}.input_bytes must be a nonnegative integer")
        if case.get("input_mode") not in ("stdin", "file") or case.get("output_mode") != "file":
            errors.append(f"{prefix} has unsupported input/output mode")
        if not isinstance(case.get("instruction_limit"), int) or case["instruction_limit"] <= 0:
            errors.append(f"{prefix}.instruction_limit must be positive")
        if not isinstance(case.get("timeout_seconds"), int) or case["timeout_seconds"] <= 0:
            errors.append(f"{prefix}.timeout_seconds must be positive")
        if case.get("reference_kind") not in ("portable", "Apple-Silicon"):
            errors.append(f"{prefix}.reference_kind is unsupported")
    expected = {(category, size) for category in ("filter", "aggregate", "sort", "string", "regex", "stream") for size in ("small", "large")}
    expected.update({("startup", "startup")})
    if not expected.issubset(coverage):
        errors.append(f"workload coverage missing: {sorted(expected - coverage)}")
    if manifest.get("state") == "frozen":
        expected_id = manifest_id(manifest)
        if manifest.get("manifest_id") != expected_id:
            errors.append("manifest_id does not match canonical manifest hash")
        if not manifest.get("calibration_evidence_references"):
            errors.append("frozen manifest requires calibration evidence references")
    return errors


def verify_input_files(manifest: dict, inputs: Path) -> list[str]:
    errors: list[str] = []
    root = inputs.resolve()
    for case in manifest["workload_cases"]:
        path = (root / case["input_path"]).resolve()
        if root not in path.parents:
            errors.append(f"unsafe input path for {case['case_id']}")
            continue
        try:
            data = path.read_bytes()
        except OSError as error:
            errors.append(f"{case['case_id']}: cannot read input: {error}")
            continue
        if len(data) != case["input_bytes"] or hashlib.sha256(data).hexdigest() != case["input_sha256"]:
            errors.append(f"{case['case_id']}: input byte count or SHA-256 mismatch")
    return errors


def read_build_metadata(path: Path) -> dict:
    metadata = json.loads(path.read_text(encoding="utf-8"))
    required = ("source_sha", "binary_sha256", "lockfile_sha256", "rustc_version", "build_command", "host")
    missing = [name for name in required if not metadata.get(name)]
    if missing:
        raise ValueError(f"build metadata missing fields: {', '.join(missing)}")
    if not re.fullmatch(r"[0-9a-f]{40}", metadata["source_sha"]):
        raise ValueError("build metadata source_sha must be a full lowercase commit SHA")
    for name in ("binary_sha256", "lockfile_sha256"):
        if not re.fullmatch(r"[0-9a-f]{64}", metadata[name]):
            raise ValueError(f"build metadata {name} must be a lowercase SHA-256 digest")
    return metadata


def executable_identity(path: Path, *, role: str, expected_sha256: str, version_args: list[str],
                        jq_version: str, asset_or_revision: str, guest_sha256: str | None = None,
                        build_metadata: dict | None = None) -> dict:
    """Hash and identify an executable before it is allowed into a measurement."""
    path = path.resolve(strict=True)
    digest = hashlib.sha256(path.read_bytes()).hexdigest()
    if digest != expected_sha256:
        raise ValueError(f"{role} executable SHA-256 mismatch: {path}")
    result = subprocess.run([str(path), *version_args], capture_output=True, timeout=30, check=False)
    version_output = (result.stdout + result.stderr).decode("utf-8", errors="replace").strip()
    if result.returncode != 0 or jq_version not in version_output:
        raise ValueError(f"{role} executable did not report jq {jq_version}: {version_output}")
    identity = {
        "role": role,
        "executable_sha256": digest,
        "asset_revision_identifier": asset_or_revision,
        "version_output": version_output,
        "jq_guest_sha256": guest_sha256,
        "distributable_filename": path.name,
    }
    if build_metadata is not None:
        if build_metadata.get("binary_sha256") != digest:
            raise ValueError(f"{role} build metadata binary hash does not match executable")
        identity.update({
            "full_source_sha": build_metadata["source_sha"],
            "lockfile_sha256": build_metadata["lockfile_sha256"],
            "rust_c_compiler_versions": {
                "rustc": build_metadata.get("rustc_version"),
                "c_compiler": build_metadata.get("c_compiler_version"),
            },
            "build_profile_and_flags": build_metadata["build_command"],
            "target_triple": build_metadata.get("target_triple"),
        })
    return identity


def validate_baseline_identity(manifest: dict, metadata: dict, batch_identity: dict | None = None) -> None:
    expected = manifest["baseline_runtime"]["revision"]
    if metadata["source_sha"] != expected:
        raise ValueError(f"baseline runtime revision mismatch: expected {expected}, got {metadata['source_sha']}")
    if batch_identity is not None and metadata != batch_identity:
        raise ValueError("batch build identity changed")


def host_identity() -> dict:
    machine = platform.machine().lower()
    if machine in ("x86_64", "amd64", "x64"):
        architecture = "AMD64" if os.name == "nt" else "x86_64"
    else:
        raise ValueError(f"benchmark host must be x86_64, got {machine}")
    if sys.platform == "linux":
        try:
            cpu_model = next(line.split(":", 1)[1].strip() for line in Path("/proc/cpuinfo").read_text().splitlines() if line.startswith("model name"))
        except (OSError, StopIteration):
            cpu_model = platform.processor() or "unknown"
    elif sys.platform == "darwin":
        cpu_model = subprocess.run(["sysctl", "-n", "machdep.cpu.brand_string"], capture_output=True, text=True, check=False).stdout.strip() or platform.processor()
    else:
        cpu_model = os.environ.get("PROCESSOR_IDENTIFIER", platform.processor()) or "unknown"
    return {
        "platform": platform.system(),
        "architecture": architecture,
        "runner_label": os.environ.get("RECARVE_RUNNER_LABEL", os.environ.get("RUNNER_NAME", "local")),
        "runner_image_version": os.environ.get("ImageVersion", os.environ.get("ImageOS", "local")),
        "cpu_model": cpu_model,
        "logical_cpu_count": os.cpu_count(),
        "os_version": platform.platform(),
        "workflow_run_id": os.environ.get("GITHUB_RUN_ID"),
        "job_id": os.environ.get("GITHUB_JOB"),
        "runner_instance_id": os.environ.get("GITHUB_RUNNER_ID", os.environ.get("RUNNER_NAME")),
    }


def comparison_environment(manifest: dict) -> dict[str, str]:
    environment = {key: value for key, value in manifest["environment_allowlist"].items()}
    for key in ("PATH", "HOME", "TMPDIR", "TEMP", "TMP", "USERPROFILE", "SYSTEMROOT"):
        if key in os.environ:
            environment[key] = os.environ[key]
    environment["NO_COLOR"] = "1"
    return environment


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    print(
        f"{args.operation} is not implemented yet; this invocation performed no measurements.",
        file=sys.stderr,
    )
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
