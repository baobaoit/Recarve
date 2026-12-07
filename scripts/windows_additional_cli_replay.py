"""Replay the pinned additional Mach-O CLI against its Apple Silicon captures."""

import argparse
from pathlib import Path
import shutil
import subprocess
import sys

from windows_benchmark import environment, revision, text_array, write_json
from windows_evidence import (
    EvidenceError, artifact, compare_captures, read_object, required_digest, verify_artifact, verify_reference,
)


def capture_case(executable, binary, data, root, case, native):
    case_id = case["id"]
    reference = read_object(Path(case["reference"]))
    verify_reference(native, reference)
    if artifact(native, binary)["sha256"] != reference["program_sha256"] or reference["id"] != case_id:
        raise EvidenceError(f"{case_id} native program or case identity differs")
    folder = root / case_id
    fixtures = folder / "fixtures"
    fixtures.mkdir(parents=True, exist_ok=False)
    shutil.copyfile(data, fixtures / "café payload.bin")
    argv = [str(executable), "run", str(binary), *text_array(case["args"])]
    env = environment({"RECARVE_INSTRUCTION_LIMIT": "20000000"})
    captures = {stream: folder / stream for stream in ("stdout", "stderr")}
    with captures["stdout"].open("wb") as out, captures["stderr"].open("wb") as err:
        result = subprocess.run(argv, cwd=folder, env=env, stdin=subprocess.DEVNULL,
                                stdout=out, stderr=err, timeout=30, check=False)
    reasons = compare_captures(reference, "candidate", captures, result.returncode)
    return dict(id=case_id, reference_id=reference["id"], status="failed" if reasons else "pass",
                exit_status=result.returncode, args=case["args"], reasons=reasons,
                **{stream: artifact(root, path) for stream, path in captures.items()})


def run(args):
    definition = read_object(args.definition)
    cases = {case["id"]: case for case in definition["cases"]}
    if sorted(cases) != ["additional-cli-failure", "additional-cli-success"] or len(definition["cases"]) != 2:
        raise EvidenceError("both pinned xxhsum cases are required")
    native = args.assets.resolve()
    binary = verify_artifact(native, definition["program"]["guest_binary"])
    data = verify_artifact(native, definition["payload"])
    executable = args.runtime.resolve()
    metadata = read_object(executable.parent / "metadata.json")
    source = revision(metadata, "source_revision")
    if (meta_hash := required_digest(metadata, "binary_sha256")) != artifact(executable.parent, executable)["sha256"]:
        raise EvidenceError("runtime executable does not match its recorded identity")
    output = args.output.resolve()
    output.mkdir(parents=True, exist_ok=False)
    results = {}
    report = dict(schema_version=1, host="windows", runtime_revision=source,
                  runtime_sha256=meta_hash, program_sha256=artifact(native, binary)["sha256"],
                  cases=results)
    for case_id, case in cases.items():
        try:
            results[case_id] = capture_case(executable, binary, data, output, case, native)
        except (OSError, ValueError, subprocess.SubprocessError) as error:
            results[case_id] = dict(id=case_id, status="unavailable", reasons=[str(error)])
        write_json(output / "results.json", report)
    return int(any(result["status"] != "pass" for result in results.values()))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for option in ("definition", "assets", "runtime", "output"):
        parser.add_argument(f"--{option}", required=True, type=Path)
    if sys.platform != "win32":
        parser.error("additional CLI replay requires Windows")
    try:
        sys.exit(run(parser.parse_args()))
    except (OSError, KeyError, ValueError) as error:
        parser.exit(1, f"{error}\n")
