"""Reproducible calibration and performance measurement for jq through Recarve."""

from __future__ import annotations

import argparse
import hashlib
from itertools import permutations
import json
import os
import platform
from pathlib import Path
import re
import subprocess
import sys
import statistics
import time
import tomllib
import uuid

from benchmark_process import run_posix
from jq_benchmark_stats import diagnose_batch
from jq_benchmark_summary import summarize as summarize_acceptance


UNICORN_PACKAGE = "unicorn-engine-sys"
UNICORN_VERSION = "2.1.5"
UNICORN_VENDOR_PATH = "vendor/unicorn-engine-sys-2.1.5"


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
    collect.add_argument("--candidate-ref", required=True, help="full commit SHA used to build the candidate")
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
    if type(manifest.get("schema_version")) is not int or manifest["schema_version"] != 1:
        errors.append("unsupported schema_version; expected 1")
    if manifest.get("state") not in ("draft", "calibrated", "frozen"):
        errors.append("state must be draft, calibrated, or frozen")
    if require_frozen and manifest.get("state") != "frozen":
        errors.append("acceptance requires a frozen manifest")
    if manifest.get("jq_version") != "1.8.1":
        errors.append("jq_version must be the pinned release 1.8.1")
    for field in ("generator_sha256",):
        value = manifest.get(field)
        if not isinstance(value, str) or len(value) != 64 or any(c not in "0123456789abcdef" for c in value):
            errors.append(f"{field} must be a lowercase SHA-256 digest")
    if not isinstance(manifest.get("generator_revision"), str) or not re.fullmatch(r"[0-9a-f]{40}", manifest.get("generator_revision", "")):
        errors.append("generator_revision must be a full lowercase commit SHA")
    toolchain = manifest.get("toolchain_selection")
    if not isinstance(toolchain, dict) or toolchain.get("rust") != "1.90.0":
        errors.append("toolchain_selection must pin Rust 1.90.0")
    environment = manifest.get("environment_allowlist")
    if not isinstance(environment, dict) or any(not isinstance(value, str) for value in environment.values()):
        errors.append("environment_allowlist must contain only string values")
    policy = manifest.get("sample_policy")
    if (not isinstance(policy, dict)
            or type(policy.get("initial")) is not int or policy["initial"] != 1
            or type(policy.get("warmup")) is not int or policy["warmup"] < 3
            or type(policy.get("measured")) is not int or policy["measured"] < 10):
        errors.append("sample_policy must include initial=1, warmup>=3, measured>=10")
    assets = manifest.get("asset_records")
    if not isinstance(assets, dict) or not {"guest", "linux-native", "windows-native", "intel-macos-native"}.issubset(assets):
        errors.append("asset_records must pin guest and all three native jq assets")
    elif any(not isinstance(v, dict) or not isinstance(v.get("sha256"), str) or not re.fullmatch(r"[0-9a-f]{64}", v["sha256"]) for v in assets.values()):
        errors.append("every asset record must contain a SHA-256 digest")
    baseline = manifest.get("baseline_runtime")
    if (not isinstance(baseline, dict)
            or not isinstance(baseline.get("revision"), str)
            or not re.fullmatch(r"[0-9a-f]{40}", baseline["revision"])):
        errors.append("baseline_runtime must pin a full lowercase 40-character source revision")
    elif not _valid_unicorn_source(baseline.get("unicorn_source"), kind="registry"):
        errors.append("baseline_runtime.unicorn_source must identify the locked registry Unicorn package")
    cases = manifest.get("workload_cases")
    if not isinstance(cases, list):
        errors.append("workload_cases must be an array")
        cases = []
    identifiers: set[str] = set()
    coverage: set[tuple[str, str]] = set()
    startup_count = 0
    for index, case in enumerate(cases):
        prefix = f"workload_cases[{index}]"
        if not isinstance(case, dict):
            errors.append(f"{prefix} must be an object")
            continue
        case_id = case.get("case_id")
        if not isinstance(case_id, str) or not re.fullmatch(r"[a-z0-9][a-z0-9-]*", case_id) or case_id in identifiers:
            errors.append(f"{prefix}.case_id must be unique and non-empty and use lowercase letters, digits or hyphens")
        identifiers.add(case_id if isinstance(case_id, str) else "")
        category, size = case.get("category"), case.get("size_class")
        startup_count += int(category == "startup" and size == "startup")
        if category not in ("startup", "filter", "aggregate", "sort", "string", "regex", "stream"):
            errors.append(f"{prefix}.category is unsupported")
        if size not in ("startup", "small", "large"):
            errors.append(f"{prefix}.size_class is unsupported")
        if isinstance(category, str) and isinstance(size, str):
            coverage.add((category, size))
        if not isinstance(case.get("jq_args"), list) or not all(isinstance(arg, str) for arg in case["jq_args"]):
            errors.append(f"{prefix}.jq_args must be an array of strings")
        rel = case.get("input_path")
        if not isinstance(rel, str) or not rel or "\\" in rel or ":" in rel or Path(rel).is_absolute() or ".." in Path(rel).parts:
            errors.append(f"{prefix}.input_path must be a safe relative path")
        digest = case.get("input_sha256")
        if not isinstance(digest, str) or len(digest) != 64:
            errors.append(f"{prefix}.input_sha256 must be a SHA-256 digest")
        elif not re.fullmatch(r"[0-9a-f]{64}", digest):
            errors.append(f"{prefix}.input_sha256 must be a lowercase SHA-256 digest")
        if not isinstance(case.get("input_bytes"), int) or isinstance(case.get("input_bytes"), bool) or case["input_bytes"] < 0:
            errors.append(f"{prefix}.input_bytes must be a nonnegative integer")
        if case.get("input_mode") not in ("stdin", "file") or case.get("output_mode") != "file":
            errors.append(f"{prefix} has unsupported input/output mode")
        if not isinstance(case.get("instruction_limit"), int) or isinstance(case.get("instruction_limit"), bool) or case["instruction_limit"] <= 0:
            errors.append(f"{prefix}.instruction_limit must be positive")
        if not isinstance(case.get("timeout_seconds"), int) or isinstance(case.get("timeout_seconds"), bool) or case["timeout_seconds"] <= 0:
            errors.append(f"{prefix}.timeout_seconds must be positive")
        if case.get("reference_kind") not in ("portable", "Apple-Silicon"):
            errors.append(f"{prefix}.reference_kind is unsupported")
    expected = {(category, size) for category in ("filter", "aggregate", "sort", "string", "regex", "stream") for size in ("small", "large")}
    expected.update({("startup", "startup")})
    if not expected.issubset(coverage):
        errors.append(f"workload coverage missing: {sorted(expected - coverage)}")
    if startup_count != 3:
        errors.append("workload coverage requires three startup cases")
    if len(cases) != 15:
        errors.append("workload coverage requires exactly 15 cases")
    if manifest.get("state") == "frozen":
        expected_id = manifest_id(manifest)
        if manifest.get("manifest_id") != expected_id:
            errors.append("manifest_id does not match canonical manifest hash")
        if not manifest.get("calibration_evidence_references"):
            errors.append("frozen manifest requires calibration evidence references")
    if isinstance(manifest, dict) and "manifest_id" in manifest:
        mid = manifest.get("manifest_id")
        if mid and (not isinstance(mid, str) or not re.fullmatch(r"[0-9a-f]{64}", mid)):
            errors.append("manifest_id must be empty or a lowercase SHA-256 digest")
    if isinstance(manifest, dict) and isinstance(manifest.get("workload_cases"), list):
        for i, case in enumerate(manifest["workload_cases"]):
            if not isinstance(case, dict):
                continue
            for field in ("expected_exit_status",):
                if not isinstance(case.get(field), int) or isinstance(case.get(field), bool):
                    errors.append(f"workload_cases[{i}].{field} must be an integer")
            if case.get("native_windows_args", []) not in ([], ["--binary"]):
                errors.append(f"workload_cases[{i}].native_windows_args must be an empty array or contain only --binary")
            if not isinstance(case.get("reference_hashes"), dict):
                errors.append(f"workload_cases[{i}].reference_hashes must be an object")
            durations = case.get("calibration_duration_ns_by_host")
            if not isinstance(durations, dict):
                errors.append(f"workload_cases[{i}].calibration_duration_ns_by_host must be an object")
            elif any(type(duration) is not int or duration <= 0 for duration in durations.values()):
                errors.append(f"workload_cases[{i}].calibration_duration_ns_by_host requires positive integer durations")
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
    if "unicorn_source" in metadata and not _valid_unicorn_source(metadata["unicorn_source"]):
        raise ValueError("build metadata unicorn_source is invalid")
    return metadata


def _valid_unicorn_source(value: object, *, kind: str | None = None) -> bool:
    if not isinstance(value, dict) or value.get("kind") not in ("registry", "vendored"):
        return False
    if kind is not None and value.get("kind") != kind:
        return False
    if value.get("version") != UNICORN_VERSION:
        return False
    if value["kind"] == "registry":
        return (set(value) == {"kind", "version", "registry_checksum"}
                and isinstance(value.get("registry_checksum"), str)
                and re.fullmatch(r"[0-9a-f]{64}", value["registry_checksum"]) is not None)
    return (set(value) == {"kind", "version", "vendor_path", "vendor_tree_oid"}
            and value.get("vendor_path") == UNICORN_VENDOR_PATH
            and isinstance(value.get("vendor_tree_oid"), str)
            and re.fullmatch(r"[0-9a-f]{40}", value["vendor_tree_oid"]) is not None)


def unicorn_source_identity(repository: Path, revision: str) -> dict[str, str]:
    """Identify the exact Unicorn package resolved by a locked Cargo build."""
    root = repository.resolve()
    command = ["cargo", "metadata", "--manifest-path", str(root / "Cargo.toml"),
               "--locked", "--format-version", "1"]
    result = subprocess.run(command, cwd=root, capture_output=True, encoding="utf-8", check=False)
    if result.returncode != 0:
        raise ValueError(f"cargo metadata failed for {root}: {result.stderr.strip()}")
    try:
        packages = json.loads(result.stdout)["packages"]
    except (json.JSONDecodeError, KeyError, TypeError) as error:
        raise ValueError("cargo metadata returned an invalid package list") from error
    matches = [package for package in packages if package.get("name") == UNICORN_PACKAGE]
    if len(matches) != 1 or matches[0].get("version") != UNICORN_VERSION:
        raise ValueError(f"Cargo must resolve exactly one {UNICORN_PACKAGE} {UNICORN_VERSION} package")
    package = matches[0]
    lock_path = root / "Cargo.lock"
    try:
        lock_packages = tomllib.loads(lock_path.read_text(encoding="utf-8"))["package"]
    except (OSError, KeyError, tomllib.TOMLDecodeError) as error:
        raise ValueError(f"cannot read Cargo.lock for Unicorn identity: {error}") from error
    locked = [item for item in lock_packages
              if item.get("name") == UNICORN_PACKAGE and item.get("version") == UNICORN_VERSION]
    if len(locked) != 1:
        raise ValueError(f"Cargo.lock must contain exactly one {UNICORN_PACKAGE} {UNICORN_VERSION} package")

    source = package.get("source")
    if isinstance(source, str) and source.startswith("registry+"):
        checksum = locked[0].get("checksum")
        if (locked[0].get("source") != source or not isinstance(checksum, str)
                or re.fullmatch(r"[0-9a-f]{64}", checksum) is None):
            raise ValueError("registry Unicorn package does not match its locked source and checksum")
        return {"kind": "registry", "version": UNICORN_VERSION, "registry_checksum": checksum}

    if source is not None:
        raise ValueError(f"unsupported Unicorn package source: {source}")
    try:
        package_manifest = Path(package["manifest_path"]).resolve()
        relative_manifest = package_manifest.relative_to(root).as_posix()
    except (KeyError, OSError, ValueError) as error:
        raise ValueError("path-based Unicorn package is outside the locked build repository") from error
    expected_manifest = f"{UNICORN_VENDOR_PATH}/Cargo.toml"
    if relative_manifest != expected_manifest or "source" in locked[0]:
        raise ValueError("path-based Unicorn package does not match the declared vendor directory")
    tree = subprocess.run(["git", "rev-parse", f"{revision}:{UNICORN_VENDOR_PATH}"], cwd=root,
                          capture_output=True, text=True, check=False)
    vendor_tree_oid = tree.stdout.strip()
    if tree.returncode != 0 or re.fullmatch(r"[0-9a-f]{40}", vendor_tree_oid) is None:
        raise ValueError(f"cannot resolve vendored Unicorn tree from commit {revision}")
    return {"kind": "vendored", "version": UNICORN_VERSION,
            "vendor_path": UNICORN_VENDOR_PATH, "vendor_tree_oid": vendor_tree_oid}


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
        "distributable_filename": path.name,
    }
    if guest_sha256 is not None:
        identity["jq_guest_sha256"] = guest_sha256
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
    expected_unicorn = manifest["baseline_runtime"].get("unicorn_source")
    if expected_unicorn is not None and metadata.get("unicorn_source") != expected_unicorn:
        raise ValueError("baseline Unicorn source identity mismatch")
    if batch_identity is not None and metadata != batch_identity:
        raise ValueError("batch build identity changed")


def validate_candidate_identity(repository: Path, revision: str, metadata: dict) -> None:
    """Check candidate metadata against the candidate commit and its committed lockfile."""
    if not re.fullmatch(r"[0-9a-f]{40}", revision):
        raise ValueError("candidate ref must be a full lowercase commit SHA")
    if metadata["source_sha"] != revision:
        raise ValueError(f"candidate runtime revision mismatch: expected {revision}, got {metadata['source_sha']}")

    commit = subprocess.run(
        ["git", "cat-file", "-t", revision], cwd=repository,
        capture_output=True, check=False,
    )
    if commit.returncode != 0 or commit.stdout.strip() != b"commit":
        raise ValueError(f"candidate ref is not an available commit: {revision}")

    lockfile = subprocess.run(
        ["git", "show", f"{revision}:Cargo.lock"], cwd=repository,
        capture_output=True, check=False,
    )
    if lockfile.returncode != 0:
        raise ValueError(f"cannot read Cargo.lock from candidate commit {revision}")
    digest = hashlib.sha256(lockfile.stdout).hexdigest()
    if metadata["lockfile_sha256"] != digest:
        raise ValueError("candidate metadata lockfile hash differs from candidate commit Cargo.lock")
    vendor_tree = subprocess.run(
        ["git", "rev-parse", f"{revision}:{UNICORN_VENDOR_PATH}"], cwd=repository,
        capture_output=True, text=True, check=False,
    )
    tree_oid = vendor_tree.stdout.strip()
    expected_unicorn = {"kind": "vendored", "version": UNICORN_VERSION,
                        "vendor_path": UNICORN_VENDOR_PATH, "vendor_tree_oid": tree_oid}
    if (vendor_tree.returncode != 0 or re.fullmatch(r"[0-9a-f]{40}", tree_oid) is None
            or metadata.get("unicorn_source") != expected_unicorn):
        raise ValueError("candidate metadata Unicorn source differs from the vendored tree in its commit")


def _generator_revision(generator: Path) -> str:
    """Return the commit that last changed the checked-in input generator."""
    result = subprocess.run(
        ["git", "log", "-1", "--format=%H", "--", str(generator)],
        cwd=generator.parents[2], capture_output=True, text=True, check=False,
    )
    revision = result.stdout.strip()
    if result.returncode != 0 or not re.fullmatch(r"[0-9a-f]{40}", revision):
        raise ValueError("cannot determine checked-in generator revision")
    return revision


def _valid_resource_sample(sample: object, expected_metric: str) -> bool:
    if not isinstance(sample, dict):
        return False
    peak = sample.get("peak_memory_bytes")
    return (isinstance(peak, int) and not isinstance(peak, bool) and peak > 0
            and sample.get("memory_metric") == expected_metric
            and not sample.get("error"))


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
        "runner_instance_id": os.environ.get("GITHUB_RUNNER_ID", os.environ.get("RUNNER_NAME", platform.node())),
    }


def comparison_environment(manifest: dict) -> dict[str, str]:
    environment = {key: value for key, value in manifest["environment_allowlist"].items()}
    for key in ("PATH", "HOME", "TMPDIR", "TEMP", "TMP", "USERPROFILE", "SYSTEMROOT"):
        if key in os.environ:
            environment[key] = os.environ[key]
    environment["NO_COLOR"] = "1"
    return environment


def _atomic_json(path: Path, value: object) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(path.name + f".{os.getpid()}.tmp")
    temporary.write_text(json.dumps(value, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    os.replace(temporary, path)


def _sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _load_manifest(path: Path, frozen: bool = False) -> dict:
    value = json.loads(path.read_text(encoding="utf-8"))
    errors = validate_manifest(value, require_frozen=frozen)
    if errors:
        raise ValueError("invalid manifest: " + "; ".join(errors))
    return value


def _command(role: str, executable: Path, guest: Path, case: dict, input_path: Path) -> list[str]:
    args = list(case["jq_args"])
    if role == "native" and os.name == "nt":
        args[:0] = case.get("native_windows_args", [])
    if case["input_mode"] == "file":
        args.append(input_path.name)
    if role == "native":
        return [str(executable), *args]
    return [str(executable), "run", str(guest), *args]


def _execute(command: list[str], cwd: Path, env: dict[str, str], input_file: Path | None,
             out_file: Path, err_file: Path, timeout: int) -> dict:
    if os.name == "nt":
        from benchmark_process import run_windows
        run = run_windows
    else:
        run = run_posix
    try:
        sample = run(command, cwd=cwd, env=env, stdin_path=input_file,
                     stdout_path=out_file, stderr_path=err_file, timeout_seconds=timeout)
    except OSError as error:
        return {"duration_ns": None, "exit_status": None, "execution_status": "measurement_error",
                "peak_memory_bytes": None, "memory_metric": None, "raw_memory_value": None,
                "conversion_rule": None, "error": str(error)}
    status = "measurement_error" if sample.status == "completed" and sample.error else sample.status
    return {"duration_ns": sample.duration_ns, "exit_status": sample.exit_status,
            "execution_status": status, "peak_memory_bytes": sample.peak_memory_bytes,
            "memory_metric": sample.memory_metric, "raw_memory_value": sample.raw_memory_value,
            "conversion_rule": sample.conversion_rule, "error": sample.error}


def calibrate(args: argparse.Namespace) -> int:
    manifest = _load_manifest(args.manifest)
    if manifest["state"] != "draft":
        raise ValueError("calibrate requires a draft manifest")
    if manifest["toolchain_selection"].get("rust") != "1.90.0":
        raise ValueError("draft manifest must pin Rust exactly to 1.90.0")
    if args.report.exists():
        raise ValueError(f"calibration report directory already exists: {args.report}")
    if errors := verify_input_files(manifest, args.inputs):
        raise ValueError("input verification failed: " + "; ".join(errors))
    generator = Path(__file__).resolve().parents[1] / "benchmarks" / "jq" / "generate_inputs.py"
    if _sha(generator) != manifest["generator_sha256"]:
        raise ValueError("input generator SHA-256 differs from manifest")
    if _generator_revision(generator) != manifest["generator_revision"]:
        raise ValueError("input generator revision differs from manifest")
    host = host_identity()
    if host["platform"] not in ("Linux", "Windows", "Darwin"):
        raise ValueError("unsupported calibration host")
    baseline_meta_path = args.baseline.resolve().parent / "metadata.json"
    if not baseline_meta_path.is_file():
        raise ValueError(f"baseline metadata.json not found beside baseline executable: {baseline_meta_path}")
    metadata = read_build_metadata(baseline_meta_path)
    validate_baseline_identity(manifest, metadata)
    if not re.match(r"^rustc 1\.90\.0(?:\s|$)", metadata["rustc_version"]):
        raise ValueError(f"calibration requires exact Rust 1.90.0, got {metadata['rustc_version']!r}")
    if metadata.get("lockfile_sha256") != manifest["baseline_runtime"].get("lockfile_sha256"):
        raise ValueError("baseline metadata lockfile hash differs from draft manifest")
    expected_asset = {"Linux": "linux-native", "Windows": "windows-native", "Darwin": "intel-macos-native"}[host["platform"]]
    native_identity = executable_identity(args.native, role="native", expected_sha256=manifest["asset_records"][expected_asset]["sha256"],
        version_args=["--version"], jq_version=manifest["jq_version"], asset_or_revision=manifest["jq_source_commit"])
    if metadata["binary_sha256"] != _sha(args.baseline):
        raise ValueError("baseline metadata binary hash does not match executable")
    guest_record = manifest["asset_records"]["guest"]
    if _sha(args.guest) != guest_record["sha256"]:
        raise ValueError("guest jq SHA-256 mismatch")
    expected = {}
    samples = []
    report = args.report
    report.mkdir(parents=True)
    env = comparison_environment(manifest)
    env["RECARVE_GUEST_ENV"] = ",".join(manifest["environment_allowlist"].keys())
    host["measurement_environment"] = dict(env)
    payload = {"schema_version": 1, "kind": "calibration", "status": "running", "host": host,
        "manifest_id": manifest.get("manifest_id") or manifest_id(manifest), "manifest_sha256": _sha(args.manifest),
        "jq_version": manifest["jq_version"], "baseline_metadata": metadata, "native_identity": native_identity,
        "guest_sha256": _sha(args.guest), "sample_policy": manifest["sample_policy"],
        "expected_references": expected, "cases": [], "created_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())}
    _atomic_json(report / "calibration.json", payload)
    for case in manifest["workload_cases"]:
        input_file = args.inputs / case["input_path"]
        case_dir = report / "artifacts" / case["case_id"]
        native_runs = []
        native_outputs = []
        native_failure = None
        for rep in range(3):
            native_out, native_err = case_dir / f"native-{rep}.stdout", case_dir / f"native-{rep}.stderr"
            native_result = _execute(_command("native", args.native.resolve(), args.guest.resolve(), case, input_file),
                args.inputs, env, input_file if case["input_mode"] == "stdin" else None,
                native_out, native_err, case["timeout_seconds"])
            native_stdout = native_out.read_bytes() if native_out.exists() else b""
            native_stderr = native_err.read_bytes() if native_err.exists() else b""
            if native_result["execution_status"] != "completed" or native_result["exit_status"] != case["expected_exit_status"]:
                native_failure = f"native run {rep} failed: {native_result}"
                native_runs.append(native_result)
                break
            if native_outputs and native_outputs[0] != (native_stdout, native_stderr, native_result["exit_status"]):
                native_failure = f"native run {rep} output was unstable"
                native_runs.append(native_result)
                break
            native_outputs.append((native_stdout, native_stderr, native_result["exit_status"]))
            native_runs.append(native_result)
        if native_failure:
            samples.append({"case_id": case["case_id"], "category": case["category"], "native_runs": native_runs,
                "correctness": "failed", "reason": native_failure})
            payload["cases"] = samples
            _atomic_json(report / "calibration.json", payload)
            continue
        native_result = dict(native_runs[0])
        native_result["duration_ns"] = int(statistics.median([r["duration_ns"] for r in native_runs]))
        native_out, native_err = case_dir / "native-0.stdout", case_dir / "native-0.stderr"
        native_stdout, native_stderr, _ = native_outputs[0]
        expected[case["case_id"]] = {"stdout_sha256": hashlib.sha256(native_stdout).hexdigest(),
             "stderr_sha256": hashlib.sha256(native_stderr).hexdigest(), "exit_status": native_result["exit_status"]}
        # Run baseline once per case: calibration checks completion/correctness and records raw artifacts.
        base_out, base_err = case_dir / "baseline.stdout", case_dir / "baseline.stderr"
        guest_env = dict(env)
        guest_env["RECARVE_INSTRUCTION_LIMIT"] = str(case["instruction_limit"])
        base_result = _execute(_command("baseline", args.baseline.resolve(), args.guest.resolve(), case, input_file),
            args.inputs, guest_env, input_file if case["input_mode"] == "stdin" else None,
            base_out, base_err, case["timeout_seconds"])
        bstdout = base_out.read_bytes() if base_out.exists() else b""
        bstderr = base_err.read_bytes() if base_err.exists() else b""
        correct = (base_result["execution_status"] == "completed" and
                   bstdout == native_stdout and bstderr == native_stderr and
                   base_result["exit_status"] == native_result["exit_status"])
        reason = None if correct else (
            "baseline execution status is " + str(base_result["execution_status"])
            if base_result["execution_status"] != "completed" else
            "baseline exit status differs from native" if base_result["exit_status"] != native_result["exit_status"] else
            "baseline stdout differs from native" if bstdout != native_stdout else
            "baseline stderr differs from native")
        if not correct and b"did not return within the instruction limit" in bstderr:
            reason = f"baseline exhausted {case['instruction_limit']} guest instructions"
        samples.append({"case_id": case["case_id"], "category": case["category"],
            "native": native_result, "baseline": base_result,
            "native_runs": native_runs,
            "correctness": "passed" if correct else "failed", "reason": reason,
            "native_stdout": native_out.relative_to(report).as_posix(), "native_stderr": native_err.relative_to(report).as_posix(),
            "baseline_stdout": base_out.relative_to(report).as_posix(), "baseline_stderr": base_err.relative_to(report).as_posix(),
            "native_stdout_sha256": hashlib.sha256(native_stdout).hexdigest(),
            "baseline_stdout_sha256": hashlib.sha256(bstdout).hexdigest()})
        payload["cases"] = samples
        payload["expected_references"] = expected
        _atomic_json(report / "calibration.json", payload)
    failed = [s["case_id"] for s in samples if s["correctness"] != "passed"]
    policy = manifest["sample_policy"]
    multiplier = int(policy["initial"] + policy["warmup"] + policy["measured"])
    projected_ns = None if failed else sum(
        s["native"]["duration_ns"] + 2 * s["baseline"]["duration_ns"] for s in samples
    ) * multiplier * 2
    payload["native_large_cases_under_one_second"] = [s["case_id"] for s in samples
        if "native" in s and next(c for c in manifest["workload_cases"] if c["case_id"] == s["case_id"])["size_class"] == "large"
        and s["native"]["duration_ns"] < 1_000_000_000]
    large_ids = {case["case_id"] for case in manifest["workload_cases"] if case["size_class"] == "large"}
    unusable_metrics = [
        sample["case_id"] for sample in samples
        if sample["case_id"] in large_ids and sample.get("correctness") == "passed"
        and any(result.get("error") or not result.get("peak_memory_bytes")
                for result in [*sample["native_runs"], sample["baseline"]])
    ]
    too_short = payload["native_large_cases_under_one_second"]
    payload["large_cases_with_unusable_memory_metrics"] = unusable_metrics
    payload["status"] = "failed" if failed or too_short or unusable_metrics else "passed"
    payload["projected_full_acceptance_seconds_per_host"] = (
        projected_ns / 1_000_000_000 if projected_ns is not None else None
    )
    payload["category_status"] = {category: ("passed" if all(s["correctness"] == "passed" for s in samples
        if next(c for c in manifest["workload_cases"] if c["case_id"] == s["case_id"])["category"] == category) else "failed")
        for category in sorted({c["category"] for c in manifest["workload_cases"]})}
    _atomic_json(report / "calibration.json", payload)
    if failed:
        print("calibration correctness failed: " + ", ".join(failed), file=sys.stderr)
    if too_short:
        print("native large-case median below one second: " + ", ".join(too_short), file=sys.stderr)
    if unusable_metrics:
        print("large cases have unusable memory metrics: " + ", ".join(unusable_metrics), file=sys.stderr)
    if payload["status"] == "failed":
        return 1
    print(f"calibration recorded {len(samples)} cases at {report}")
    return 0


def freeze(args: argparse.Namespace) -> int:
    draft = _load_manifest(args.manifest)
    if draft["state"] != "draft":
        raise ValueError("freeze requires a draft manifest")
    expected_hosts = {"Linux", "Windows", "Darwin"}
    if len(args.calibration) != len(expected_hosts):
        raise ValueError("freeze requires exactly three calibration reports")
    generator = Path(__file__).resolve().parents[1] / "benchmarks" / "jq" / "generate_inputs.py"
    if _sha(generator) != draft["generator_sha256"]:
        raise ValueError("input generator SHA-256 differs from manifest")
    if _generator_revision(generator) != draft["generator_revision"]:
        raise ValueError("input generator revision differs from manifest")
    reports = []
    seen = set()
    for directory in args.calibration:
        report_path = directory / "calibration.json"
        value = json.loads(report_path.read_text(encoding="utf-8"))
        if not isinstance(value, dict):
            raise ValueError(f"invalid calibration report root: {report_path}")
        if value.get("schema_version") != 1 or value.get("kind") != "calibration" or value.get("status") != "passed":
            raise ValueError(f"invalid calibration report: {report_path}")
        host_info = value.get("host")
        host = host_info.get("platform") if isinstance(host_info, dict) else None
        if host in seen:
            raise ValueError(f"duplicate calibration host: {host}")
        seen.add(host)
        if value.get("manifest_sha256") != _sha(args.manifest):
            raise ValueError(f"calibration manifest hash mismatch: {report_path}")
        if value.get("jq_version") != draft["jq_version"] or value.get("guest_sha256") != draft["asset_records"]["guest"]["sha256"]:
            raise ValueError(f"calibration asset identity mismatch: {report_path}")
        asset_name = {"Linux": "linux-native", "Windows": "windows-native", "Darwin": "intel-macos-native"}.get(host)
        native_identity = value.get("native_identity")
        if asset_name is None or not isinstance(native_identity, dict) or native_identity.get("executable_sha256") != draft["asset_records"][asset_name]["sha256"]:
            raise ValueError(f"calibration native asset identity mismatch: {report_path}")
        baseline_metadata = value.get("baseline_metadata")
        if (not isinstance(baseline_metadata, dict)
                or baseline_metadata.get("source_sha") != draft["baseline_runtime"]["revision"]
                or baseline_metadata.get("lockfile_sha256") != draft["baseline_runtime"].get("lockfile_sha256")
                or baseline_metadata.get("unicorn_source") != draft["baseline_runtime"].get("unicorn_source")
                or not isinstance(baseline_metadata.get("rustc_version"), str)
                or not re.match(r"^rustc 1\.90\.0(?:\s|$)", baseline_metadata["rustc_version"])):
            raise ValueError(f"calibration baseline revision mismatch: {report_path}")
        case_rows = value.get("cases")
        expected_case_ids = [c["case_id"] for c in draft["workload_cases"]]
        if (not isinstance(case_rows, list) or len(case_rows) != len(expected_case_ids)
                or any(not isinstance(c, dict) for c in case_rows)
                or [c.get("case_id") for c in case_rows] != expected_case_ids):
            raise ValueError(f"calibration case coverage mismatch: {report_path}")
        if any(c.get("correctness") != "passed" for c in case_rows):
            raise ValueError(f"calibration contains correctness failures: {report_path}")
        expected_refs = value.get("expected_references")
        if not isinstance(expected_refs, dict) or set(expected_refs) != set(expected_case_ids):
            raise ValueError(f"calibration reference coverage mismatch: {report_path}")
        durations = {}
        expected_metric = "peak_committed_process_bytes" if host == "Windows" else "peak_resident_bytes"
        for row in case_rows:
            case_id = row["case_id"]
            expected_exit = next(c["expected_exit_status"] for c in draft["workload_cases"] if c["case_id"] == case_id)
            native, baseline = row.get("native"), row.get("baseline")
            native_runs = row.get("native_runs")
            if (not isinstance(native, dict) or not isinstance(baseline, dict)
                    or not isinstance(native_runs, list) or len(native_runs) != 3
                    or any(not isinstance(run, dict) or run.get("execution_status") != "completed"
                           or run.get("exit_status") != expected_exit for run in native_runs)
                    or native.get("execution_status") != "completed"
                    or native.get("exit_status") != expected_exit
                    or baseline.get("execution_status") != "completed"
                    or baseline.get("exit_status") != expected_exit):
                raise ValueError(f"calibration contains failed execution evidence: {report_path}/{case_id}")
            duration = native.get("duration_ns")
            run_durations = [run.get("duration_ns") for run in native_runs]
            if (any(not isinstance(d, int) or isinstance(d, bool) or d <= 0 for d in run_durations)
                    or duration != int(statistics.median(run_durations))):
                raise ValueError(f"calibration native median does not match its three positive samples: {report_path}/{case_id}")
            baseline_duration = baseline.get("duration_ns")
            if not isinstance(baseline_duration, int) or isinstance(baseline_duration, bool) or baseline_duration <= 0:
                raise ValueError(f"calibration has invalid baseline duration: {report_path}/{case_id}")
            durations[case_id] = duration
            if next(c for c in draft["workload_cases"] if c["case_id"] == case_id)["size_class"] == "large":
                if any(not _valid_resource_sample(result, expected_metric) for result in [*native_runs, baseline]):
                    raise ValueError(f"calibration has invalid large-case resource metrics: {report_path}/{case_id}")
        for case_id, reference in expected_refs.items():
            if (not isinstance(reference, dict)
                    or not isinstance(reference.get("stdout_sha256"), str)
                    or not re.fullmatch(r"[0-9a-f]{64}", reference["stdout_sha256"])
                    or not isinstance(reference.get("stderr_sha256"), str)
                    or not re.fullmatch(r"[0-9a-f]{64}", reference["stderr_sha256"])
                    or reference.get("exit_status") != next(c["expected_exit_status"] for c in draft["workload_cases"] if c["case_id"] == case_id)):
                raise ValueError(f"calibration has invalid reference evidence: {report_path}/{case_id}")
        for case in draft["workload_cases"]:
            if case["size_class"] == "large" and durations[case["case_id"]] < 1_000_000_000:
                raise ValueError(f"large native calibration median below 1s: {host}/{case['case_id']}")
            case.setdefault("calibration_duration_ns_by_host", {})[host.lower()] = durations[case["case_id"]]
        reports.append({"host": host, "path": str(report_path), "sha256": _sha(report_path)})
    if seen != expected_hosts:
        raise ValueError(f"calibration requires exactly Linux, Windows, Darwin; got {sorted(seen)}")
    for case in draft["workload_cases"]:
        refs = []
        for directory in args.calibration:
            calibration = json.loads((directory / "calibration.json").read_text(encoding="utf-8"))
            refs.append(calibration["expected_references"].get(case["case_id"]))
        if any(ref is None for ref in refs) or any(ref != refs[0] for ref in refs[1:]):
            raise ValueError(f"native reference output differs or is missing across hosts: {case['case_id']}")
        if case["reference_kind"] == "portable":
            case["reference_hashes"] = dict(refs[0])
    frozen = dict(draft)
    frozen["state"] = "frozen"
    frozen["calibration_evidence_references"] = reports
    frozen["manifest_id"] = manifest_id(frozen)
    errors = validate_manifest(frozen, require_frozen=True)
    if errors:
        raise ValueError("cannot freeze manifest: " + "; ".join(errors))
    if args.output.exists():
        current = json.loads(args.output.read_text(encoding="utf-8"))
        if current != frozen:
            raise ValueError(f"refusing to overwrite a different frozen manifest: {args.output}")
        print(f"frozen manifest already matches: {args.output}")
        return 0
    _atomic_json(args.output, frozen)
    print(f"frozen manifest {frozen['manifest_id']} -> {args.output}")
    return 0


def _build_role_identity(executable: Path, metadata: dict, role: str, guest_sha: str) -> dict:
    digest = _sha(executable)
    if metadata["binary_sha256"] != digest:
        raise ValueError(f"{role} metadata binary hash mismatch")
    identity = {"role": role, "executable_sha256": digest, "asset_revision_identifier": metadata["source_sha"],
        "version_output": f"Recarve source {metadata['source_sha']} with jq {guest_sha}", "jq_guest_sha256": guest_sha,
        "full_source_sha": metadata["source_sha"], "lockfile_sha256": metadata["lockfile_sha256"],
        "rust_c_compiler_versions": {"rustc": metadata["rustc_version"], "c_compiler": metadata.get("c_compiler_version")},
        "build_profile_and_flags": metadata["build_command"], "target_triple": metadata.get("target_triple"),
        "distributable_filename": executable.name}
    if "unicorn_source" in metadata:
        identity["unicorn_source"] = metadata["unicorn_source"]
    return identity


def execution_orders(policy: dict) -> list[list[str]]:
    orders = policy.get("execution_orders")
    expected = set(permutations(("native", "baseline", "candidate")))
    if (not isinstance(orders, list) or len(orders) != len(expected)
            or any(not isinstance(order, list) or any(not isinstance(role, str) for role in order)
                   for order in orders)
            or {tuple(order) for order in orders} != expected):
        raise ValueError("sample_policy must declare all six distinct role execution permutations")
    return orders


def collect(args: argparse.Namespace) -> int:
    manifest = _load_manifest(args.manifest, frozen=True)
    policy = manifest["sample_policy"]
    orders = execution_orders(policy)
    if args.report.exists():
        raise ValueError(f"report directory must be new: {args.report}")
    if errors := verify_input_files(manifest, args.inputs):
        raise ValueError("input verification failed: " + "; ".join(errors))
    generator = Path(__file__).resolve().parents[1] / "benchmarks" / "jq" / "generate_inputs.py"
    if _sha(generator) != manifest["generator_sha256"]:
        raise ValueError("input generator SHA-256 differs from frozen manifest")
    if _generator_revision(generator) != manifest["generator_revision"]:
        raise ValueError("input generator revision differs from frozen manifest")
    host = host_identity()
    base_meta = read_build_metadata(args.baseline.resolve().parent / "metadata.json")
    cand_meta = read_build_metadata(args.candidate.resolve().parent / "metadata.json")
    validate_baseline_identity(manifest, base_meta)
    for label, metadata in (("baseline", base_meta), ("candidate", cand_meta)):
        if not re.match(r"^rustc 1\.90\.0(?:\s|$)", metadata["rustc_version"]):
            raise ValueError(f"{label} build must use Rust 1.90.0")
    if base_meta["lockfile_sha256"] != manifest["baseline_runtime"]["lockfile_sha256"]:
        raise ValueError("baseline lockfile hash mismatch")
    repository = Path(__file__).resolve().parents[1]
    validate_candidate_identity(repository, args.candidate_ref, cand_meta)
    if base_meta != cand_meta and base_meta.get("host") != cand_meta.get("host"):
        raise ValueError("baseline and candidate build metadata host differs")
    expected_asset = {"Linux": "linux-native", "Windows": "windows-native", "Darwin": "intel-macos-native"}[host["platform"]]
    native_identity = executable_identity(args.native, role="native", expected_sha256=manifest["asset_records"][expected_asset]["sha256"],
        version_args=["--version"], jq_version=manifest["jq_version"], asset_or_revision=manifest["jq_source_commit"])
    guest_sha = _sha(args.guest)
    if guest_sha != manifest["asset_records"]["guest"]["sha256"]:
        raise ValueError("guest jq SHA-256 mismatch")
    identities = [native_identity, _build_role_identity(args.baseline.resolve(), base_meta, "baseline", guest_sha),
        _build_role_identity(args.candidate.resolve(), cand_meta, "candidate", guest_sha)]
    report = args.report
    report.mkdir(parents=True)
    env = comparison_environment(manifest)
    env["RECARVE_GUEST_ENV"] = ",".join(manifest["environment_allowlist"].keys())
    host["measurement_environment"] = dict(env)
    result = {"schema_version": 1, "report_id": str(uuid.uuid4()), "manifest_id": manifest["manifest_id"],
        "manifest_sha256": _sha(args.manifest), "host": host, "executable_identities": identities,
        "batch_id": args.batch, "sample_policy": policy, "cases": [c["case_id"] for c in manifest["workload_cases"]],
        "calibration_evidence_references": manifest["calibration_evidence_references"],
        "samples": [], "setup_failures": [], "compatibility_evidence_references": [], "collection_status": "running",
        "created_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())}
    _atomic_json(report / "results.json", result)
    role_paths = {"native": args.native.resolve(), "baseline": args.baseline.resolve(), "candidate": args.candidate.resolve()}
    for case in manifest["workload_cases"]:
        for phase, count in (("initial", policy["initial"]), ("warmup", policy["warmup"]), ("measured", policy["measured"])):
            for round_index in range(count):
                order = orders[round_index % len(orders)]
                for role in order:
                    input_path = args.inputs / case["input_path"]
                    sample_id = f"{case['case_id']}-{role}-{phase}-{round_index:03d}"
                    artifact_dir = report / "artifacts" / case["case_id"] / role
                    stdout_path, stderr_path = artifact_dir / f"{sample_id}.stdout", artifact_dir / f"{sample_id}.stderr"
                    role_env = dict(env)
                    if role != "native":
                        role_env["RECARVE_INSTRUCTION_LIMIT"] = str(case["instruction_limit"])
                    start = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
                    process = _execute(_command(role, role_paths[role], args.guest.resolve(), case, input_path),
                        args.inputs, role_env, input_path if case["input_mode"] == "stdin" else None,
                        stdout_path, stderr_path, case["timeout_seconds"])
                    stdout_hash = _sha(stdout_path) if stdout_path.exists() else None
                    stderr_hash = _sha(stderr_path) if stderr_path.exists() else None
                    ref = case.get("reference_hashes", {})
                    correctness = ("passed" if process["execution_status"] == "completed" and
                        process["exit_status"] == case["expected_exit_status"] and
                        stdout_hash is not None and stderr_hash is not None and
                        stdout_hash == ref.get("stdout_sha256") and stderr_hash == ref.get("stderr_sha256") else "failed")
                    sample = {"sample_id": sample_id, "case_id": case["case_id"], "role": role,
                        "batch_id": args.batch, "phase": phase, "round_index": round_index,
                        "execution_order": order, "started_at": start, **process,
                        # Every observation is a fresh process. Filesystem cache state is
                        # uncontrolled; no cache flush or cold-cache claim is made.
                        "cache_conditions": {
                            "process": "fresh_process",
                            "filesystem_cache": "uncontrolled_shared_os_cache",
                            "cache_flush": False,
                            "description": ("fresh process; filesystem cache state uncontrolled; no cache flush; "
                                            "prior samples may have warmed shared caches" if phase != "initial" else
                                            "fresh process; filesystem cache state uncontrolled; no cache flush")
                        },
                        "stdout_path": stdout_path.relative_to(report).as_posix(), "stderr_path": stderr_path.relative_to(report).as_posix(),
                        "stdout_sha256": stdout_hash, "stderr_sha256": stderr_hash,
                        "correctness": correctness, "error_details": None if correctness == "passed" else
                            process.get("error") or "exit status or exact stdout/stderr differs from frozen reference"}
                    result["samples"].append(sample)
                    _atomic_json(report / "results.json", result)
    result["collection_status"] = "passed" if all(s["correctness"] == "passed" and s["execution_status"] == "completed" for s in result["samples"]) else "failed"
    _atomic_json(report / "results.json", result)
    diagnostic = diagnose_batch(result, manifest, report)
    if diagnostic["report_validation"]["errors"] or diagnostic["report_validation"]["incomplete"]:
        result["collection_status"] = "incomplete"
        _atomic_json(report / "results.json", result)
        diagnostic = diagnose_batch(result, manifest, report)
    _atomic_json(report / "diagnostic.json", diagnostic)
    if diagnostic["report_validation"]["errors"] or diagnostic["report_validation"]["incomplete"]:
        return 2
    return 0 if result["collection_status"] == "passed" else 1


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        if args.operation == "calibrate":
            return calibrate(args)
        if args.operation == "freeze":
            return freeze(args)
        if args.operation == "collect":
            return collect(args)
        if args.operation == "summarize":
            _load_manifest(args.manifest, frozen=True)
            return summarize_acceptance(args.manifest, args.report, args.compatibility, args.output)
        print(f"{args.operation} is not implemented yet", file=sys.stderr)
        return 2
    except (OSError, ValueError, KeyError, TypeError, json.JSONDecodeError, subprocess.SubprocessError) as error:
        print(f"error: {error}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
