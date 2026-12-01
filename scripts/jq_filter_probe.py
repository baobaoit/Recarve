"""Run the focused, file-backed jq large-filter diagnostic."""

from __future__ import annotations

import argparse
import hashlib
import importlib.util
import json
import math
import os
import statistics
import sys
import time
from pathlib import Path

import jq_benchmark as bench

EXPECTED_BYTES = 34_661_450
EXPECTED_SHA256 = "e640d80483776a030e32f3cec5fedade210132d5e5b24e0c6b4540a55fdda8b1"
RECORD_COUNT = 350_000
INSTRUCTION_LIMIT = 50_000_000_000
BASELINE_TIMEOUT_SECONDS = 420


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("manifest", "native", "baseline", "guest", "report"):
        parser.add_argument(f"--{name}", required=True, type=Path)
    return parser


def _digest(path: Path) -> dict:
    data = path.read_bytes()
    return {"bytes": len(data), "sha256": hashlib.sha256(data).hexdigest()}


def _capture(path: Path) -> dict:
    if not path.exists():
        return {"bytes": None, "sha256": None, "present": False}
    return {**_digest(path), "present": True}


def _run(role: str, executable: Path, guest: Path, case: dict, input_path: Path,
         report: Path, env: dict[str, str], timeout: int, run_id: str) -> dict:
    artifact = report / "artifacts"
    artifact.mkdir(parents=True, exist_ok=True)
    stdout, stderr = artifact / f"{run_id}.stdout", artifact / f"{run_id}.stderr"
    result = bench._execute(bench._command(role, executable.resolve(), guest.resolve(), case, input_path),
                            input_path.parent, env, input_path, stdout, stderr, timeout)
    return {
        **result,
        "run_id": run_id,
        "timeout_seconds": timeout,
        "instruction_limit": INSTRUCTION_LIMIT if role == "baseline" else None,
        "stdout": _capture(stdout),
        "stderr": _capture(stderr),
    }


def _failure_classification(result: dict, expected_exit: int, stderr_path: Path | None = None) -> str:
    if result["execution_status"] == "timeout":
        return "timeout"
    if result["execution_status"] != "completed":
        return result["execution_status"]
    if stderr_path is not None and stderr_path.exists() and b"did not return within the instruction limit" in stderr_path.read_bytes():
        return "instruction-limit-exceeded"
    if result["exit_status"] != expected_exit:
        return "exit-status-mismatch"
    return "none"


def run_probe(args: argparse.Namespace) -> int:
    if args.report.exists():
        raise ValueError(f"report directory already exists: {args.report}")
    manifest = bench._load_manifest(args.manifest)
    if manifest["state"] != "draft":
        raise ValueError("filter probe requires the tracked draft manifest")
    source_case = next((c for c in manifest["workload_cases"] if c.get("case_id") == "filter-large"), None)
    if source_case is None:
        raise ValueError("draft manifest has no filter-large template")
    case = json.loads(json.dumps(source_case))
    case["generator"]["record_count"] = RECORD_COUNT
    case["instruction_limit"] = INSTRUCTION_LIMIT

    generator_path = Path(__file__).resolve().parents[1] / "benchmarks" / "jq" / "generate_inputs.py"
    if bench._sha(generator_path) != manifest["generator_sha256"]:
        raise ValueError("input generator SHA-256 differs from draft manifest")
    spec = importlib.util.spec_from_file_location("jq_probe_generator", generator_path)
    if spec is None or spec.loader is None:
        raise ValueError("cannot load canonical input generator")
    generator = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(generator)
    # Preserve the original diagnostic fixture's repeated values array while
    # using canonical record ordering and compact JSON serialization.
    data = b"".join(
        generator.canonical_bytes({**generator.build_record(i, 0), "values": [i % 97 for _ in range(16)]}) + b"\n"
        for i in range(RECORD_COUNT)
    )
    actual_sha = hashlib.sha256(data).hexdigest()
    if len(data) != EXPECTED_BYTES or actual_sha != EXPECTED_SHA256:
        raise ValueError(f"generated filter-large identity mismatch: {len(data)} bytes sha256={actual_sha}")

    host = bench.host_identity()
    if host["platform"] not in ("Linux", "Windows", "Darwin"):
        raise ValueError(f"unsupported host platform: {host['platform']}")
    native_key = {"Linux": "linux-native", "Windows": "windows-native", "Darwin": "intel-macos-native"}[host["platform"]]
    native_identity = bench.executable_identity(
        args.native, role="native", expected_sha256=manifest["asset_records"][native_key]["sha256"],
        version_args=["--version"], jq_version=manifest["jq_version"], asset_or_revision=manifest["jq_source_commit"])
    baseline_metadata_path = args.baseline.resolve().parent / "metadata.json"
    metadata = bench.read_build_metadata(baseline_metadata_path)
    bench.validate_baseline_identity(manifest, metadata)
    required_rust = manifest["toolchain_selection"]["rust"]
    if metadata["rustc_version"].split()[1:2] != [required_rust]:
        raise ValueError(f"baseline metadata Rust version differs from draft pin: {metadata['rustc_version']!r}")
    if metadata["lockfile_sha256"] != manifest["baseline_runtime"]["lockfile_sha256"]:
        raise ValueError("baseline metadata lockfile hash differs from draft manifest")
    if metadata["binary_sha256"] != bench._sha(args.baseline):
        raise ValueError("baseline metadata binary hash does not match executable")
    baseline_identity = bench._build_role_identity(args.baseline, metadata, "baseline", manifest["asset_records"]["guest"]["sha256"])
    guest_sha = bench._sha(args.guest)
    if guest_sha != manifest["asset_records"]["guest"]["sha256"]:
        raise ValueError("guest jq SHA-256 mismatch")

    args.report.mkdir(parents=True)
    input_path = args.report / "filter-large.jsonl"
    input_path.write_bytes(data)
    env = bench.comparison_environment(manifest)
    env["RECARVE_GUEST_ENV"] = ",".join(manifest["environment_allowlist"].keys())
    env["RECARVE_INSTRUCTION_LIMIT"] = str(INSTRUCTION_LIMIT)
    payload = {
        "schema_version": 1, "kind": "filter-probe", "status": "running",
        "case_id": "filter-large", "input_variant": "diagnostic-filter-boundary-values-repeat-i-mod-97",
        "input_mode": "stdin", "input": {"path": input_path.name, "bytes": len(data), "sha256": actual_sha},
        "baseline_metadata_path": str(baseline_metadata_path),
        "host": host, "identities": {"native": native_identity, "baseline": baseline_identity, "guest_sha256": guest_sha},
        "limits": {"native_timeout_seconds": case["timeout_seconds"], "baseline_timeout_seconds": BASELINE_TIMEOUT_SECONDS,
                   "instruction_limit": INSTRUCTION_LIMIT},
        "native_runs": [], "baseline_run": None, "comparisons": {},
        "created_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
    }
    bench._atomic_json(args.report / "filter-probe.json", payload)
    all_ok = True
    expected = case["expected_exit_status"]
    native_runs = []
    for index in range(3):
        result = _run("native", args.native, args.guest, case, input_path, args.report, env,
                      case["timeout_seconds"], f"native-{index}")
        result["failure_classification"] = _failure_classification(result, expected, args.report / "artifacts" / f"native-{index}.stderr")
        native_runs.append(result)
        payload["native_runs"] = native_runs
        bench._atomic_json(args.report / "filter-probe.json", payload)
    elapsed = [r["duration_ns"] for r in native_runs
               if isinstance(r.get("duration_ns"), (int, float)) and not isinstance(r["duration_ns"], bool)
               and math.isfinite(r["duration_ns"]) and r["duration_ns"] > 0]
    payload["native_median_ns"] = statistics.median(elapsed) if len(elapsed) == 3 else None
    payload["native_median_under_1s"] = payload["native_median_ns"] is not None and payload["native_median_ns"] < 1_000_000_000
    baseline = _run("baseline", args.baseline, args.guest, case, input_path, args.report, env,
                    BASELINE_TIMEOUT_SECONDS, "baseline")
    baseline["failure_classification"] = _failure_classification(baseline, expected, args.report / "artifacts" / "baseline.stderr")
    payload["baseline_run"] = baseline
    def raw(run_id: str, suffix: str) -> bytes | None:
        path = args.report / "artifacts" / f"{run_id}.{suffix}"
        return path.read_bytes() if path.exists() else None

    stable = len(native_runs) == 3 and all(
        (raw(f"native-{i}", "stdout"), raw(f"native-{i}", "stderr"), r["exit_status"]) ==
        (raw("native-0", "stdout"), raw("native-0", "stderr"), native_runs[0]["exit_status"])
        for i, r in enumerate(native_runs[1:], 1))
    baseline_duration = baseline.get("duration_ns")
    baseline_timed = (isinstance(baseline_duration, (int, float)) and not isinstance(baseline_duration, bool)
                      and math.isfinite(baseline_duration) and baseline_duration > 0)
    captures_present = all(r["stdout"]["present"] and r["stderr"]["present"] for r in native_runs)
    captures_present = captures_present and baseline["stdout"]["present"] and baseline["stderr"]["present"]
    successful = (all(r["failure_classification"] == "none" for r in native_runs)
                  and baseline["failure_classification"] == "none" and baseline_timed
                  and payload["native_median_ns"] is not None and captures_present)
    native_ref = native_runs[0] if native_runs else {}
    stdout_match = captures_present and raw("native-0", "stdout") == raw("baseline", "stdout")
    stderr_match = captures_present and raw("native-0", "stderr") == raw("baseline", "stderr")
    exit_match = native_ref.get("exit_status") == baseline.get("exit_status")
    payload["comparisons"] = {
        "native_runs_byte_exact_stable": stable,
        "native_vs_baseline_stdout_byte_exact": stdout_match,
        "native_vs_baseline_stderr_byte_exact": stderr_match,
        "native_vs_baseline_exit_status_equal": exit_match,
        "native_vs_baseline_byte_exact_match": stdout_match and stderr_match and exit_match,
    }
    all_ok = successful and stable and stdout_match and stderr_match and exit_match
    payload["status"] = "completed" if all_ok else "failed"
    payload["failure_classification"] = "none" if all_ok else "execution-or-correctness-failure"
    sample_policy = manifest["sample_policy"]
    invocations = sum(sample_policy[phase] for phase in ("initial", "warmup", "measured"))
    payload["projected_filter_batch_seconds"] = (
        invocations * (payload["native_median_ns"] + 2 * baseline_duration) / 1_000_000_000
        if all_ok else None
    )
    bench._atomic_json(args.report / "filter-probe.json", payload)
    summary_path = os.environ.get("GITHUB_STEP_SUMMARY")
    if summary_path:
        native_seconds = (payload["native_median_ns"] / 1_000_000_000
                          if payload["native_median_ns"] is not None else None)
        guest_seconds = (baseline["duration_ns"] / 1_000_000_000
                         if isinstance(baseline.get("duration_ns"), int) else None)
        lines = ["## jq filter-large diagnostic", "",
                 f"- Completion: `{payload['status']}` (classification: `{payload['failure_classification']}`)",
                 f"- Input: {len(data)} bytes, SHA-256 `{actual_sha}`",
                 f"- Native median: `{native_seconds}` seconds; under 1 second: `{payload['native_median_under_1s']}`",
                 f"- Baseline guest: `{guest_seconds}` seconds; timeout: {BASELINE_TIMEOUT_SECONDS}s; instruction cap: {INSTRUCTION_LIMIT}",
                 f"- Projected filter-only batch with baseline in both Recarve roles: `{payload['projected_filter_batch_seconds']}` seconds",
                 f"- Byte-exact stdout/stderr/exit match: `{payload['comparisons']['native_vs_baseline_byte_exact_match']}`",
                 f"- Output byte counts: native stdout `{native_ref.get('stdout', {}).get('bytes')}`, guest stdout `{baseline['stdout']['bytes']}`, native stderr `{native_ref.get('stderr', {}).get('bytes')}`, guest stderr `{baseline['stderr']['bytes']}`",
                 "- Run classifications: " + ", ".join([f"native-{i} `{r['failure_classification']}`" for i, r in enumerate(native_runs)] + [f"baseline `{baseline['failure_classification']}`"]),
                 f"- Baseline metadata: `{baseline_metadata_path}`; source ref `{metadata['source_sha']}`"]
        with Path(summary_path).open("a", encoding="utf-8") as summary:
            summary.write("\n".join(lines) + "\n")
    return 0 if all_ok else 1


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        return run_probe(args)
    except (OSError, ValueError, KeyError, TypeError, json.JSONDecodeError) as error:
        print(f"error: {error}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
