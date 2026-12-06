"""Replay the same portable ARM64 reference cases on each x86_64 host."""

import argparse
import hashlib
import json
from pathlib import Path
import subprocess
import sys

from jq_compat import CASES, JQ_SHA256, SUITES
from windows_evidence import artifact, read_object, required_digest


HOSTS = ("windows", "linux", "intel_macos")
# Successful native shell steps capture stdout and imply exit 0. The
# descriptors fixture captures stderr and the exit fixture records its status.
CASES_PORTABLE = {
    "add42": (("add42.o", "8"), "add42-stdout.txt", None, 0),
    "exit42": (("run", "exit42"), None, None, "exit42-status.txt"),
    "write-stdout": (("run", "write-stdout"), "write-stdout.txt", None, "write-status.txt"),
    "write-chained": (("run", "write-chained"), "write-chained.txt", None, 0),
    "heap": (("run", "heap"), "heap-output.txt", None, 0),
    "memory": (("run", "memory"), "memory-output.txt", None, 0),
    "descriptors": (("run", "descriptors"), "descriptors.out", "descriptors.err", 0),
    "qsort": (("run", "qsort"), "qsort-output.txt", None, 0),
}


def definition_artifact(repo, path):
    """Hash the UTF-8 definition with LF regardless of checkout settings."""
    name = path.resolve().relative_to(repo.resolve()).as_posix()
    data = path.read_text(encoding="utf-8").encode("utf-8")
    return {"path": name, "sha256": hashlib.sha256(data).hexdigest(), "size_bytes": len(data)}


def replay(executable, reference, report, host, revision):
    report.mkdir(parents=True, exist_ok=False)
    native = read_object(reference / "runtime-metadata.json")
    corpus = required_digest(native, "results_sha256")
    results = {}
    for case, (args, stdout, stderr, status) in CASES_PORTABLE.items():
        record = {"status": "unavailable"}
        out, err = (report / f"{case}.{suffix}" for suffix in ("stdout", "stderr"))
        try:
            expected_out = (reference / stdout).read_bytes() if stdout else b""
            expected_err = (reference / stderr).read_bytes() if stderr else b""
            expected_exit = int((reference / status).read_text()) if isinstance(status, str) else status
            binary = args[1] if args[0] == "run" else args[0]
            paths = (binary, stdout, stderr, status if isinstance(status, str) else None)
            inputs = [artifact(reference, reference / path) for path in paths if path]
            with out.open("wb") as output, err.open("wb") as errors:
                result = subprocess.run(
                    [str(executable.resolve()), *args], cwd=reference,
                    stdin=subprocess.DEVNULL, stdout=output, stderr=errors,
                    timeout=60, check=False,
                )
            matched = (out.read_bytes(), err.read_bytes(), result.returncode) == (
                expected_out, expected_err, expected_exit,
            )
            record.update(status="pass" if matched else "failed", exit_status=result.returncode,
                          expected_exit_status=expected_exit, reference_artifacts=inputs)
        except (OSError, ValueError, subprocess.TimeoutExpired) as error:
            record["reason"] = str(error)
        for label, path in (("stdout", out), ("stderr", err)):
            if path.is_file():
                record[label] = artifact(report, path)
        results[case] = record
    payload = {"schema_version": 1, "host": host, "runtime_revision": revision,
               "reference_sha256": corpus, "cases": results}
    (report / "results.json").write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
    return 0 if all(row["status"] == "pass" for row in results.values()) else 1


def inventory(repo, reference, output):
    workflow = repo / ".github/workflows/jq-compatibility.yml"
    # Read the pinned source identity from the workflow that collects these IDs.
    tag = next(line.split(":", 1)[1].strip() for line in workflow.read_text(encoding="utf-8").splitlines()
               if line.strip().startswith("JQ_SOURCE_COMMIT:"))
    source = read_object(reference / "runtime-metadata.json")
    corpus = required_digest(source, "results_sha256")
    definitions = [definition_artifact(repo, path) for path in (
        workflow, Path(__file__), repo / "scripts/jq_compat.py", reference / "runtime-metadata.json",
    )]
    entries = []
    for host in HOSTS:
        suites = {
            "jq": {case: f"jq:{tag}:{JQ_SHA256}:{case}" for case in (*SUITES, *CASES)},
            "arm64_fixture": {
                case: f"arm64:{corpus}:{case}" for case in CASES_PORTABLE
            },
        }
        for suite, cases in suites.items():
            for case, reference_id in cases.items():
                entries.append(dict(id=case, suite=suite, host=host, reference_id=reference_id,
                                    baseline_expectation="observed", candidate_expectation="preserve"))
    payload = {"schema_version": 1, "definition_artifacts": definitions, "entries": entries}
    output.parent.mkdir(parents=True, exist_ok=True)
    with output.open("x", encoding="utf-8") as stream:
        json.dump(payload, stream, indent=2)
        stream.write("\n")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    run = commands.add_parser("replay")
    run.add_argument("--recarve", type=Path, required=True)
    run.add_argument("--reference", type=Path, required=True)
    run.add_argument("--report", type=Path, required=True)
    run.add_argument("--host", choices=HOSTS, required=True)
    run.add_argument("--runtime-revision", required=True)
    define = commands.add_parser("inventory")
    define.add_argument("--repo", type=Path, default=Path.cwd())
    define.add_argument("--reference", type=Path, required=True)
    define.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    if args.command == "replay":
        return replay(args.recarve, args.reference, args.report, args.host, args.runtime_revision)
    inventory(args.repo, args.reference, args.output)
    return 0


if __name__ == "__main__":
    sys.exit(main())
