"""Evaluate the current GitHub Actions attempt from downloaded jq artifacts."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path
import re

import jq_benchmark as benchmark


HOSTS = {
    "linux": ("linux-x86_64", "ubuntu-24.04"),
    "windows": ("windows-x86_64", "windows-2025"),
    "intel-macos": ("intel-macos-x86_64", "macos-15-intel"),
}


def portable_references(manifest: dict, report: Path, revision: str, root: Path) -> dict:
    """Use verified native captures whose bytes match frozen portable references."""
    if not report.is_file():
        return {}
    try:
        samples = json.loads(report.read_text(encoding="utf-8"))["samples"]
    except (OSError, UnicodeError, KeyError, ValueError):
        return {}
    if not isinstance(samples, list):
        return {}
    by_case = {
        sample.get("case_id"): sample for sample in samples if isinstance(sample, dict)
        and isinstance(sample.get("case_id"), str)
        and sample.get("role") == "native" and sample.get("phase") == "initial"
        and sample.get("execution_status") == "completed" and sample.get("correctness") == "passed"
    }
    references = {}
    for case in manifest["workload_cases"]:
        if case["reference_kind"] != "portable":
            continue
        case_id = case["case_id"]
        sample = by_case.get(case_id, {})
        if sample.get("exit_status") != case["expected_exit_status"]:
            continue
        entry = {"revision": revision, "exit_status": sample["exit_status"]}
        for stream in ("stdout", "stderr"):
            relative_path = sample.get(f"{stream}_path")
            if not isinstance(relative_path, str):
                break
            path = (report.parent / relative_path).resolve()
            if not path.is_relative_to(report.parent.resolve()) or not path.is_file():
                break
            digest = benchmark._sha(path)
            if digest != case["reference_hashes"].get(f"{stream}_sha256"):
                break
            entry[f"{stream}_path"] = path.relative_to(root.resolve()).as_posix()
            entry[f"{stream}_sha256"] = digest
        else:
            references[case_id] = entry
    return references


def apple_silicon_references(manifest: dict, revision: str, root: Path) -> dict:
    """Index checked-in Apple Silicon raw captures for declared cases."""
    references = {}
    for case in manifest["workload_cases"]:
        if case["reference_kind"] != "Apple-Silicon":
            continue
        case_id = case["case_id"]
        reference_dir = Path("benchmarks/jq/references")
        try:
            exit_status = int((reference_dir / f"{case_id}.exit").read_text(encoding="ascii"))
        except (OSError, ValueError):
            continue
        if exit_status != case["expected_exit_status"]:
            continue
        entry = {"revision": revision, "exit_status": exit_status}
        for stream in ("stdout", "stderr"):
            filename = f"{case_id}.{stream}"
            source = reference_dir / filename
            if not source.is_file():
                break
            contents = source.read_bytes()
            digest = hashlib.sha256(contents).hexdigest()
            if digest != case["reference_hashes"].get(f"{stream}_sha256"):
                break
            relative = Path("apple-silicon-references") / filename
            (root / relative.parent).mkdir(exist_ok=True)
            (root / relative).write_bytes(contents)
            entry[f"{stream}_path"] = relative.as_posix()
            entry[f"{stream}_sha256"] = digest
        else:
            references[case_id] = entry
    return references


def validate_setup(manifest_path: Path, baseline: str, candidate: str, manifest_id: str) -> dict:
    manifest = benchmark._load_manifest(manifest_path, frozen=True)
    if any(not re.fullmatch(r"[0-9a-f]{40}", sha) for sha in (baseline, candidate)):
        raise ValueError("acceptance requires full baseline and candidate commit SHAs")
    if baseline == candidate:
        raise ValueError("baseline and candidate revisions must differ")
    if manifest["manifest_id"] != manifest_id or manifest["baseline_runtime"]["revision"] != baseline:
        raise ValueError("workflow manifest identity or baseline differs from the frozen manifest")
    return manifest


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--preflight", action="store_true")
    args = parser.parse_args()
    root = Path("target/jq-benchmark")
    artifacts = root / "acceptance-artifacts"
    output = root / "comparison"
    manifest_path = Path("benchmarks/jq/manifest.json")
    baseline, candidate = os.environ["BASELINE_SHA"], os.environ["CANDIDATE_SHA"]
    summary_path = output / "summary.md"
    try:
        manifest = validate_setup(manifest_path, baseline, candidate, os.environ["MANIFEST_ID"])
    except (OSError, ValueError) as error:
        message = f"Acceptance setup incomplete: {error}"
        print(message)
        if args.preflight:
            return 2
        output.mkdir(parents=True, exist_ok=True)
        summary_path.write_text(f"## jq acceptance\n\n{message}\n", encoding="utf-8")
        with Path(os.environ["GITHUB_STEP_SUMMARY"]).open("a", encoding="utf-8") as summary:
            summary.write(summary_path.read_text(encoding="utf-8"))
        benchmark._atomic_json(output / "comparison.json", {
            "schema_version": 1, "acceptance_status": "inconclusive", "inconclusive_reasons": [message],
        })
        return 2

    if args.preflight:
        return 0
    root.mkdir(parents=True, exist_ok=True)
    attempt = os.environ["GITHUB_RUN_ATTEMPT"]

    report_files = [
        artifacts / f"jq-acceptance-{host}-batch-{batch}-{baseline}-{candidate}-attempt-{attempt}" / "results.json"
        for host, _ in HOSTS.values() for batch in ("A", "B")
    ]
    guest = manifest["asset_records"]["guest"]["sha256"]
    index = {
        "schema_version": 1, "guest_sha256": guest,
        "baseline_revision": baseline, "candidate_revision": candidate,
        "reference": {"revision": baseline, "guest_sha256": guest,
                      "path": f"acceptance-artifacts/jq-macos-arm64-baseline-attempt{attempt}-{baseline}/native-report"},
        "reports": {
            host: {role: {"revision": revision,
                          "path": f"acceptance-artifacts/jq-recarve-{runner}-report-attempt{attempt}-{revision}"}
                   for role, revision in (("baseline", baseline), ("candidate", candidate))}
            for host, (_, runner) in HOSTS.items()
        },
        "benchmark_references": {
            **portable_references(manifest, report_files[0], baseline, root),
            **apple_silicon_references(manifest, baseline, root),
        },
        "setup_failures": [
            f"{label}: {os.environ[key]}" for label, key in (
                ("batch artifact download", "BATCH_DOWNLOAD"), ("compatibility artifact download", "COMPATIBILITY_DOWNLOAD"),
                ("baseline jq compatibility collection", "BASELINE_COMPATIBILITY"),
                ("candidate jq compatibility collection", "CANDIDATE_COMPATIBILITY"),
                ("baseline ARM64 reference replay", "BASELINE_REPLAY"),
                ("candidate ARM64 reference replay", "CANDIDATE_REPLAY"),
            ) if os.environ[key] != "success"
        ],
    }
    index_path = root / "compatibility-index.json"
    benchmark._atomic_json(index_path, index)
    argv = ["summarize", "--manifest", str(manifest_path), "--compatibility", str(index_path), "--output", str(output)]
    for path in report_files:
        argv.extend(["--report", str(path)])
    status = benchmark.main(argv)
    with Path(os.environ["GITHUB_STEP_SUMMARY"]).open("a", encoding="utf-8") as summary:
        summary.write(summary_path.read_text(encoding="utf-8") if summary_path.is_file()
                      else "## jq acceptance\n\nNo comparison summary was produced. Inspect the evaluator logs.\n")
    return status


if __name__ == "__main__":
    raise SystemExit(main())
