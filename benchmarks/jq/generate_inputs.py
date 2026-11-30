#!/usr/bin/env python3
"""Generate deterministic, bounded jq benchmark inputs from a manifest."""

from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
import sys


def canonical_bytes(value: object) -> bytes:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")


def build_record(index: int, seed: int) -> dict[str, object]:
    value = index + seed
    values = [(value + offset) % 97 for offset in range(16)]
    return {"value": value, "values": values, "text": f"record-{value:08d}"}


def build_input(case: dict[str, object]) -> bytes:
    params = case["generator"]
    if case["category"] == "startup":
        return b'{"a":1}\n'
    count = int(params["record_count"])
    if count < 1 or count > int(params.get("maximum_records", 1_000_000)):
        raise ValueError(f"record_count out of bounds for {case['case_id']}")
    seed = int(params.get("seed", 0))
    return b"".join(canonical_bytes(build_record(i, seed)) + b"\n" for i in range(count))


def generate(manifest_path: Path, output_dir: Path) -> None:
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    if manifest.get("schema_version") != 1:
        raise ValueError("unsupported manifest schema_version")
    cases = manifest.get("workload_cases")
    if not isinstance(cases, list) or not cases:
        raise ValueError("manifest workload_cases must be a non-empty list")
    output_dir.mkdir(parents=True, exist_ok=True)
    seen: set[str] = set()
    for case in cases:
        case_id = case.get("case_id")
        rel = Path(str(case.get("input_path", "")))
        if not case_id or case_id in seen:
            raise ValueError(f"missing or duplicate case_id: {case_id!r}")
        seen.add(case_id)
        if rel.is_absolute() or ".." in rel.parts or not rel.parts:
            raise ValueError(f"unsafe input_path for {case_id}")
        data = build_input(case)
        digest = hashlib.sha256(data).hexdigest()
        if len(data) != case.get("input_bytes") or digest != case.get("input_sha256"):
            raise ValueError(f"generated input bytes/hash mismatch for {case_id}; refusing to overwrite")
        destination = (output_dir / rel).resolve()
        if output_dir.resolve() not in destination.parents:
            raise ValueError(f"input_path escapes output directory for {case_id}")
        destination.parent.mkdir(parents=True, exist_ok=True)
        destination.write_bytes(data)
        print(f"{case_id}: {len(data)} bytes sha256={digest} -> {destination}")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--manifest", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args()
    try:
        generate(args.manifest, args.output)
    except (OSError, ValueError, KeyError, TypeError, json.JSONDecodeError) as error:
        print(f"error: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
