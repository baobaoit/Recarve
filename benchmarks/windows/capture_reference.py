"""Capture a native fixture's immutable binary, stream and exit references."""

import argparse
from contextlib import nullcontext
import json
from pathlib import Path
import platform
import re
import subprocess
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts"))
from windows_evidence import EvidenceError, artifact, read_object, verify_reference


def positive_int(text):
    value = int(text)
    if value <= 0:
        raise argparse.ArgumentTypeError("must be positive")
    return value


def capture(args):
    machine = platform.machine().lower()
    if args.kind == "apple_silicon" and not (sys.platform == "darwin" and machine == "arm64"):
        raise EvidenceError("Apple Silicon reference capture requires native macOS ARM64")
    if args.kind == "native_windows_jq" and not (sys.platform == "win32" and machine == "amd64"):
        raise EvidenceError("native Windows jq reference capture requires Windows x86_64")
    if not re.fullmatch(r"[a-z0-9][a-z0-9_-]*", args.id):
        raise EvidenceError("case ID must contain only lowercase letters, digits, underscores or hyphens")
    rule_record = read_object(args.substitutions) if args.substitutions else {"path_substitutions": []}
    cwd = args.cwd.resolve(strict=True)
    binary = args.binary.resolve(strict=True)
    binary_record = artifact(args.assets, binary)
    output = args.assets / "references" / args.id
    output.mkdir(parents=True, exist_ok=False)
    stdout, stderr = output / "stdout", output / "stderr"
    argv = [str(binary), *(args.arguments[1:] if args.arguments[:1] == ["--"] else args.arguments)]
    provenance = {
        "argv": argv, "cwd": str(cwd), "host": platform.platform(),
        "program": binary_record, "timeout_seconds": args.timeout,
        "stdin": artifact(args.stdin.parent, args.stdin) if args.stdin else None,
    }
    try:
        with stdout.open("wb") as out, stderr.open("wb") as err:
            with args.stdin.open("rb") if args.stdin else nullcontext(subprocess.DEVNULL) as stdin:
                result = subprocess.run(argv, cwd=cwd, stdin=stdin, stdout=out, stderr=err,
                                        timeout=args.timeout, check=False)
        provenance["exit_status"] = result.returncode
        if result.returncode != args.expect_exit:
            raise EvidenceError(f"{args.id}: exit {result.returncode}, expected {args.expect_exit}")
        reference = {
            "id": args.id, "kind": args.kind, "host_id": args.host_id,
            "program_sha256": binary_record["sha256"], "stdout": artifact(args.assets, stdout),
            "stderr": artifact(args.assets, stderr), "exit_status": result.returncode,
            "path_substitutions": rule_record.get("path_substitutions"),
        }
        verify_reference(args.assets, reference)
        write_json(output / "reference.json", reference)
    except (OSError, ValueError, subprocess.TimeoutExpired) as error:
        provenance["error"] = str(error)
        raise
    finally:
        write_json(output / "provenance.json", provenance)


def write_json(path, value):
    path.write_text(json.dumps(value, indent=2) + "\n", encoding="utf-8", newline="\n")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--id", required=True)
    parser.add_argument("--kind", choices=("apple_silicon", "native_windows_jq"), required=True)
    parser.add_argument("--host-id", required=True)
    parser.add_argument("--assets", type=Path, required=True)
    parser.add_argument("--binary", type=Path, required=True)
    parser.add_argument("--cwd", type=Path, required=True)
    parser.add_argument("--stdin", type=Path)
    parser.add_argument("--timeout", type=positive_int, required=True)
    parser.add_argument("--expect-exit", type=int, default=0)
    parser.add_argument("--substitutions", type=Path, help="JSON object containing path_substitutions")
    parser.add_argument("arguments", nargs=argparse.REMAINDER)
    args = parser.parse_args()
    try:
        capture(args)
    except (OSError, ValueError, subprocess.TimeoutExpired) as error:
        parser.exit(1, f"{error}\n")


if __name__ == "__main__":
    main()
