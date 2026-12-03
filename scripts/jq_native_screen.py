"""Three-runner native-only screening for the 350k aggregate and filter fixtures."""

from __future__ import annotations

import argparse
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import platform
import statistics
import sys
import time

import jq_benchmark as bench

FIXTURES = {
    "native-aggregate-screen": {
        "bytes": 34_661_555,
        "sha256": "636ee9a369c3eeed13d49dd1f8fa302cfe8468c33d5caa889a6b68728a21f82e",
        "args": ["-n", "reduce inputs as $r (0; . + $r.value)"],
        "expected": str(sum(range(350_000))).encode() + b"\n",
        "variant": "canonical-build-input-350000-seed-0",
    },
    "native-filter-screen": {
        "bytes": 34_661_450,
        "sha256": "e640d80483776a030e32f3cec5fedade210132d5e5b24e0c6b4540a55fdda8b1",
        "args": ["-c", "select(.value % 2 == 0) | {value}"],
        "expected": b"".join((json.dumps({"value": i}, separators=(",", ":")) + "\n").encode()
                               for i in range(0, 350_000, 2)),
        "variant": "build-record-350000-with-values-repeat-i-mod-97",
    },
}
TIMEOUT_SECONDS = 900


def build_data(case_id: str, generator) -> bytes:
    if case_id == "native-aggregate-screen":
        case = {"case_id": case_id, "category": "aggregate",
                "generator": {"record_count": 350_000, "seed": 0}}
        return generator.build_input(case)
    return b"".join(
        generator.canonical_bytes({**generator.build_record(i, 0), "values": [i % 97 for _ in range(16)]}) + b"\n"
        for i in range(350_000)
    )


def digest(path: Path) -> dict:
    data = path.read_bytes()
    return {"bytes": len(data), "sha256": hashlib.sha256(data).hexdigest()}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--manifest", type=Path, default=Path("benchmarks/jq/draft.json"))
    parser.add_argument("--native", required=True, type=Path)
    parser.add_argument("--report", required=True, type=Path)
    args = parser.parse_args()
    if args.report.exists():
        raise ValueError(f"report directory already exists: {args.report}")
    manifest = bench._load_manifest(args.manifest)
    generator_path = Path(__file__).resolve().parents[1] / "benchmarks/jq/generate_inputs.py"
    if bench._sha(generator_path) != manifest["generator_sha256"]:
        raise ValueError("generator SHA-256 differs from the pinned draft manifest")
    spec = importlib.util.spec_from_file_location("jq_native_screen_generator", generator_path)
    if spec is None or spec.loader is None:
        raise ValueError("cannot load canonical input generator")
    generator = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(generator)
    host = bench.host_identity()
    native_key = {"Linux": "linux-native", "Windows": "windows-native", "Darwin": "intel-macos-native"}.get(host["platform"])
    if native_key is None:
        raise ValueError(f"unsupported native screening host: {host['platform']}")
    identity = bench.executable_identity(
        args.native, role="native", expected_sha256=manifest["asset_records"][native_key]["sha256"],
        version_args=["--version"], jq_version="1.8.1", asset_or_revision=manifest["jq_source_commit"])
    args.report.mkdir(parents=True)
    fixtures_dir = args.report / "inputs"
    artifacts_dir = args.report / "artifacts"
    fixtures_dir.mkdir()
    artifacts_dir.mkdir()
    env = bench.comparison_environment(manifest)
    rows = []
    for case_id, definition in FIXTURES.items():
        data = build_data(case_id, generator)
        actual_sha = hashlib.sha256(data).hexdigest()
        if len(data) != definition["bytes"] or actual_sha != definition["sha256"]:
            raise ValueError(f"{case_id} fixture identity mismatch: {len(data)} bytes sha256={actual_sha}")
        input_path = fixtures_dir / f"{case_id}.jsonl"
        input_path.write_bytes(data)
        runs = []
        for index in range(3):
            run_id = f"{case_id}-{index + 1}"
            stdout_path, stderr_path = artifacts_dir / f"{run_id}.stdout", artifacts_dir / f"{run_id}.stderr"
            command = [str(args.native.resolve())]
            if os.name == "nt":
                command.append("--binary")
            command.extend(definition["args"])
            sample = bench._execute(command, args.report.resolve(), env, input_path.resolve(),
                                    stdout_path, stderr_path, TIMEOUT_SECONDS)
            output_ok = stdout_path.exists() and stdout_path.read_bytes() == definition["expected"]
            stderr_ok = stderr_path.exists() and stderr_path.read_bytes() == b""
            correct = (sample["execution_status"] == "completed" and sample["exit_status"] == 0
                       and sample["error"] is None and output_ok and stderr_ok)
            runs.append({**sample, "run_id": run_id, "command": command,
                         "correct": correct,
                         "stdout": digest(stdout_path) if stdout_path.exists() else None,
                         "stderr": digest(stderr_path) if stderr_path.exists() else None,
                         "stdout_matches_expected": output_ok, "stderr_empty": stderr_ok})
        durations = [run["duration_ns"] for run in runs if isinstance(run.get("duration_ns"), int)]
        rows.append({"case_id": case_id, "input_variant": definition["variant"],
                     "input": {"path": str(input_path.relative_to(args.report)), **digest(input_path)},
                     "expected_output": {"bytes": len(definition["expected"]),
                                         "sha256": hashlib.sha256(definition["expected"]).hexdigest(),
                                         "exit_status": 0, "stderr_bytes": 0},
                     "runs": runs, "median_duration_ns": statistics.median(durations) if len(durations) == 3 else None,
                     "median_seconds": statistics.median(durations) / 1e9 if len(durations) == 3 else None,
                     "all_three_correct": len(runs) == 3 and all(run["correct"] for run in runs)})
    report = {"schema_version": 1, "kind": "native-350k-screen", "created_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
              "host": host, "platform": platform.platform(), "native_identity": identity,
              "manifest_sha256": bench._sha(args.manifest), "generator_sha256": bench._sha(generator_path),
              "timeout_seconds": TIMEOUT_SECONDS, "input_mode": "file-backed stdin/stdout/stderr",
              "results": rows, "status": "passed" if all(row["all_three_correct"] for row in rows) else "failed"}
    bench._atomic_json(args.report / "report.json", report)
    print(json.dumps(report, indent=2))
    return 0 if report["status"] == "passed" else 1


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except (OSError, ValueError, KeyError, TypeError, json.JSONDecodeError) as error:
        print(f"error: {error}", file=sys.stderr)
        raise SystemExit(1)
