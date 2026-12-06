"""Prepare deterministic Windows suite inputs and the draft manifest."""

import argparse
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts"))
from windows_benchmark import write_json
from windows_evidence import EvidenceError, artifact, read_object, verify_reference

BASELINE = "918be47e80a46d24c0d1414d5da8dbdeac58cc53"
SETTINGS = {"LC_ALL": "C", "LANG": "C", "TZ": "UTC", "NO_COLOR": "1", "TERM": "dumb"}
JQ_CASES = (
    ("jq-version", "startup", ["--version"], None, None, 10000000),
    ("jq-stdin", "processing", ["-c", "."], "stdin.jsonl", None, 100000000),
    ("jq-file", "processing", ["-c", ".", "named.jsonl"], None, "named.jsonl", 100000000),
)
FIXTURES = (
    ("alloc-churn", "allocation", "alloc_churn", ["128"], 128, 100000000),
    ("alloc-resize", "allocation", "alloc_resize", ["128"], 128, 100000000),
    ("compute-u64", "compute", "compute_u64", ["1000000"], 1000000, 100000000),
    ("compute-branches", "compute", "compute_u64", ["1000000", "branches"], 1000000, 100000000),
)


def input_data(args):
    args.inputs.mkdir(parents=True, exist_ok=True)
    for filename, bias in (("stdin.jsonl", 0), ("named.jsonl", 257)):
        records = (json.dumps({"id": i + bias, "values": [i % 17, i % 29]},
                              separators=(",", ":")) for i in range(256))
        (args.inputs / filename).write_bytes(("\n".join(records) + "\n").encode("utf-8"))


def case(args, key, category, program, argv, instructions, units=None, unit=None,
         stdin=None, named=None, native=None):
    expected = read_object(args.assets / "references" / key / "reference.json")
    verify_reference(args.assets, expected)
    if expected["id"] != key:
        raise EvidenceError(f"{key}: reference identity differs")
    return {"id": key, "category": category, "program": program, "args": argv,
            "cwd": ".", "env": SETTINGS, "stdin": artifact(args.inputs, args.inputs / stdin) if stdin else None,
            "input_files": [artifact(args.inputs, args.inputs / named)] if named else [],
            "output_mode": "file", "timeout_seconds": 30, "instruction_limit": instructions,
            "work": dict(units=units, unit=unit) if units is not None else None,
            "reference": expected, "native_jq_args": native}


def draft(args):
    pinned = read_object(ROOT / "benchmarks/jq/draft.json")
    binaries = {}
    for role, field in (("guest", "guest_binary"), ("windows-native", "native_windows_binary")):
        definition = pinned["asset_records"][role]
        result = artifact(args.assets, args.assets / definition["filename"])
        if result["sha256"] != definition["sha256"]:
            raise EvidenceError(f"jq {role} failed release hash verification")
        binaries[field] = result
    jq = dict(id="jq", release=pinned["jq_version"], source_revision=pinned["jq_source_commit"],
              build_identity="Upstream pinned jq release binaries", **binaries)
    cases = [case(args, key, category, jq, argv, limit,
                  256 if category == "processing" else None, "records", stdin, named, ["--binary", *argv])
             for key, category, argv, stdin, named, limit in JQ_CASES]
    compiler = (args.assets / "fixtures/compiler.txt").read_text(encoding="utf-8").strip()
    source = (args.assets / "fixtures/source-revision.txt").read_text(encoding="utf-8").strip()
    for key, category, name, argv, units, limit in FIXTURES:
        flags = "-O2" if name == "compute_u64" else "-O0"
        program = dict(id=name, release="windows-suite-v1", source_revision=source,
                       guest_binary=artifact(args.assets, args.assets / "fixtures" / name),
                       native_windows_binary=None,
                       build_identity=f"{compiler}; -arch arm64 {flags} -fno-stack-protector -Wl,-fixup_chains")
        units_name = "iterations" if category == "compute" else "allocation rounds"
        cases.append(case(args, key, category, program, argv, limit, units, units_name))
    write_json(args.output, dict(schema_version=1, state="draft", manifest_id=None,
                                 baseline_revision=BASELINE, cases=cases, calibration_evidence=[],
                                 sample_policy={"warmups_per_role": 3, "samples_per_role": 10}))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    inputs = sub.add_parser("inputs")
    inputs.add_argument("--inputs", required=True, type=Path)
    inputs.set_defaults(entry=input_data)
    build = sub.add_parser("draft")
    for field in ("inputs", "assets", "output"):
        build.add_argument(f"--{field}", required=True, type=Path)
    build.set_defaults(entry=draft)
    args = parser.parse_args()
    try:
        args.entry(args)
    except (OSError, ValueError) as error:
        parser.exit(1, f"{error}\n")


if __name__ == "__main__":
    main()
