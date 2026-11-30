"""Run the jq 1.8.1 release suites and compare Recarve to the native baseline."""

import argparse
import hashlib
import json
import math
import os
from pathlib import Path, PureWindowsPath
import platform
import signal
import subprocess
import tempfile
import time

SUITES = (
    "mantest", "jqtest", "shtest", "utf8test", "base64test", "uritest",
    "optionaltest", "onigtest", "manonigtest",
)
LONG_INSTRUCTION_SUITES = frozenset(("mantest", "jqtest", "onigtest"))
CASES = {
    "version": (["--version"], b""),
    "json-add": (["add"], b"[6,12,24]\n"),
    "json-field": (["-c", ".a"], b'{"a":[1,2,3]}\n'),
    "stream": (["--stream", "-c", "."], b'{"a":[42]}\n'),
    "null-input": (["-n", "2 + 3"], b""),
    "raw-output": (["-r", ".name"], b'{"name":"Recarve"}\n'),
    "oniguruma": (["-n", '"foo123" | capture("(?<number>[0-9]+)")'], b""),
    "base64": (["-n", '"Recarve" | @base64 | @base64d'], b""),
    "uri": (["-n", '"a b" | @uri'], b""),
    "json-file": (["-c", ".", "tests/modules/data.json"], b""),
    "rawfile": (["-n", "--rawfile", "data", "tests/modules/data.json", "$data"], b""),
    "slurpfile": (["-n", "--slurpfile", "data", "tests/modules/data.json", "$data"], b""),
    "filter-file": (["-n", "-f", "tests/yes-main-program.jq"], b""),
    "compile-error": (["recarve_missing_filter"], b""),
    "exit-status": (["-n", "halt_error(7)"], b""),
}
JQ_SHA256 = "a9fe3ea2f86dfc72f6728417521ec9067b343277152b114f4e98d8cb0e263603"
SOURCE_COMMIT = "4467af7068b1bcd7f882defff6e7ea674c5357f4"


def run(command, cwd, env, stdin, report, name, timeout):
    started = time.monotonic()
    status = "completed"
    code = None
    with (report / f"{name}.stdout").open("wb") as stdout,          (report / f"{name}.stderr").open("wb") as stderr:
        with subprocess.Popen(
            command, cwd=cwd, env=env, stdin=subprocess.PIPE, stdout=stdout,
            stderr=stderr, start_new_session=os.name != "nt",
        ) as process:
            try:
                process.communicate(stdin, timeout=timeout)
                code = process.returncode
            except subprocess.TimeoutExpired:
                status = "timed out"
                if os.name == "nt":
                    subprocess.run(
                        ["taskkill", "/PID", str(process.pid), "/T", "/F"],
                        capture_output=True, check=False,
                    )
                else:
                    try:
                        os.killpg(process.pid, signal.SIGKILL)
                    except ProcessLookupError:
                        pass
                process.wait()
    result = {"status": status, "exit": code, "seconds": round(time.monotonic() - started, 2)}
    print(f"{name}: {status}, exit={code}, {result['seconds']}s", flush=True)
    return result


def windows_path_to_msys(path: str | Path) -> str:
    """Convert a Windows drive path to Git Bash's /<drive>/... form."""
    windows_path = PureWindowsPath(path)
    drive = windows_path.drive
    if len(drive) != 2 or drive[1] != ":":
        raise ValueError(f"expected an absolute Windows drive path, got {path!s}")
    suffix = str(windows_path)[len(drive):].replace("\\", "/")
    return f"/{drive[0].lower()}{suffix}"


def positive_instruction_limit(value: str) -> int:
    """Parse a positive guest instruction limit for selected long suites."""
    try:
        limit = int(value)
    except ValueError as error:
        raise argparse.ArgumentTypeError("instruction limit must be a positive integer") from error
    if limit < 1:
        raise argparse.ArgumentTypeError("instruction limit must be a positive integer")
    return limit


def collect(args):
    long_suite_limit = getattr(args, "long_suite_instruction_limit", None)
    if long_suite_limit is not None and args.recarve is None:
        raise SystemExit("--long-suite-instruction-limit requires --recarve")
    root = args.source.resolve()
    report = args.report.resolve()
    report.mkdir(parents=True, exist_ok=True)
    (report / "results.json").unlink(missing_ok=True)
    binary = args.binary.resolve()
    if hashlib.sha256(binary.read_bytes()).hexdigest() != JQ_SHA256:
        raise SystemExit("Unexpected jq Mach-O SHA-256")
    revision = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=root, text=True).strip()
    if revision != SOURCE_COMMIT:
        raise SystemExit(f"Unexpected jq suite commit: {revision}")
    bash = "bash"
    env = os.environ.copy()
    if os.name == "nt":
        bash = str(Path(env.get("ProgramFiles", "C:/Program Files"), "Git", "bin", "bash.exe"))
    env.pop("JQ", None)
    env.update({
        "LC_ALL": "C",
        "RECARVE_GUEST_ENV": "HOME,JQ_COLORS,LANG,LC_ALL,LC_TIME,NO_COLOR,PAGER,TZ",
        "JQ_MACHO": str(binary),
        "RECARVE_JQ": str(args.recarve.resolve()) if args.recarve else "",
    })
    # The shell tests also call jq by name via PATH. Preserve the exact argv
    # created by the test script instead of rewriting jq queries under MSYS.
    wrapper = root / "jq"
    wrapper.write_bytes(b"""#!/bin/sh
if [ -n "$RECARVE_JQ" ]; then
    if command -v cygpath >/dev/null 2>&1; then
        RECARVE_JQ=$(cygpath -u "$RECARVE_JQ")
        export RECARVE_MSYS_TMPDIR=$(cygpath -aw /tmp)
        # The macOS guest uses HOME where native Windows jq falls back to USERPROFILE.
        if [ -z "${HOME+x}" ] && [ -n "${USERPROFILE:-}" ]; then
            export HOME="$USERPROFILE"
        fi
    fi
    export MSYS2_ARG_CONV_EXCL='*'
    exec "$RECARVE_JQ" run "$JQ_MACHO" "$@"
fi
exec "$JQ_MACHO" "$@"
""")
    wrapper.chmod(0o755)

    results = {
        "runner": f"{platform.system()} {platform.machine()}",
        "binary_sha256": JQ_SHA256,
        "suite_commit": revision,
        "results": {},
    }
    write_results(report, results)
    for name in SUITES:
        suite_env = env
        if name in LONG_INSTRUCTION_SUITES and args.recarve and long_suite_limit is not None:
            suite_env = env.copy()
            suite_env["RECARVE_INSTRUCTION_LIMIT"] = str(long_suite_limit)
        results["results"][name] = run(
            [bash, "--posix", *(["-x"] if name == "shtest" else []), f"./tests/{name}"], root, suite_env, b"", report, name, args.suite_timeout,
        )
        write_results(report, results)
    for name, (options, stdin) in CASES.items():
        if name == "json-file":
            json_file = root / "tests/modules/data.json"
            if os.name == "nt" and args.recarve:
                options = ["-c", ".", windows_path_to_msys(json_file.resolve())]
            else:
                options = ["-c", ".", str(json_file.resolve())]
        command = [str(args.recarve.resolve()), "run", str(binary)] if args.recarve else [str(binary)]
        results["results"][name] = run(
            command + options, root, env, stdin, report, name, min(args.suite_timeout, 60),
        )
        write_results(report, results)


def write_results(report: Path, results: dict) -> None:
    """Replace results.json atomically so interrupted collection stays readable."""
    temporary_path = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w",
            encoding="utf-8",
            dir=report,
            prefix="results.json.",
            suffix=".tmp",
            delete=False,
        ) as temporary_file:
            temporary_path = Path(temporary_file.name)
            json.dump(results, temporary_file, indent=2)
            temporary_file.write("\n")
        temporary_path.replace(report / "results.json")
    finally:
        if temporary_path is not None:
            temporary_path.unlink(missing_ok=True)


def load_report(directory: Path) -> dict:
    """Load and validate the required identity fields in a runner report."""
    results_path = directory / "results.json"
    try:
        report = json.loads(results_path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError) as error:
        raise ValueError(f"cannot read {results_path}: {error}") from error
    if not isinstance(report, dict):
        raise ValueError(f"{results_path} must contain a JSON object")

    runner = report.get("runner")
    if not isinstance(runner, str) or not runner.strip():
        raise ValueError(f"{results_path} has no valid runner")
    if report.get("binary_sha256") != JQ_SHA256:
        raise ValueError(f"{results_path} does not identify the pinned jq executable")
    if report.get("suite_commit") != SOURCE_COMMIT:
        raise ValueError(f"{results_path} does not identify the pinned jq test revision")
    if not isinstance(report.get("results"), dict):
        raise ValueError(f"{results_path} has no valid results object")
    return report


def validate_result(record: object, side: str) -> str | None:
    """Return a readable validation error for one test result, if any."""
    if not isinstance(record, dict):
        return f"missing or invalid {side} result"
    status = record.get("status")
    if status not in ("completed", "timed out"):
        return f"invalid {side} status"
    seconds = record.get("seconds")
    if (
        isinstance(seconds, bool)
        or not isinstance(seconds, (int, float))
        or (isinstance(seconds, float) and not math.isfinite(seconds))
        or seconds < 0
    ):
        return f"invalid {side} duration"
    exit_code = record.get("exit")
    if status == "completed":
        if isinstance(exit_code, bool) or not isinstance(exit_code, int):
            return f"invalid {side} exit status"
    elif exit_code is not None:
        return f"invalid {side} timeout exit status"
    return None


def summarize(args):
    local = None
    native = None
    local_error = None
    native_error = None
    try:
        local = load_report(args.report)
    except ValueError as error:
        local_error = str(error)

    if args.baseline:
        try:
            native = load_report(args.baseline)
        except ValueError as error:
            native_error = str(error)
        if native is not None and native["runner"] != "Darwin arm64":
            native_error = f"native report runner is {native['runner']}, expected Darwin arm64"
            native = None
    else:
        native = local
        native_error = local_error
        if native is not None and native["runner"] != "Darwin arm64":
            native_error = f"native report runner is {native['runner']}, expected Darwin arm64"
            native = None

    runner = local["runner"] if local is not None else f"{platform.system()} {platform.machine()}"
    lines = [
        f"## jq compatibility · {runner}",
        "",
        f"jq source: `{SOURCE_COMMIT}`  ",
        f"Mach-O SHA-256: `{JQ_SHA256}`",
        "",
        "| Group or case | Native exit | Observed exit | Result |",
        "| --- | --- | --- | --- |",
    ]
    failures = 0
    for name in (*SUITES, *CASES):
        differences = []
        expected_native_exit = {"compile-error": 3, "exit-status": 7}.get(name, 0)
        expected = native["results"].get(name) if native is not None else None
        actual = local["results"].get(name) if local is not None else None
        expected_exit = "—"
        actual_exit = "—"

        if native_error:
            differences.append(f"native report invalid: {native_error}")
        elif expected is not None:
            issue = validate_result(expected, "native")
            if issue:
                differences.append(issue)
            elif expected["status"] != "completed" or expected["exit"] != expected_native_exit:
                differences.append("native baseline failed")
            expected_exit = expected["exit"] if expected["exit"] is not None else "—"
        else:
            differences.append("missing native result")

        if local_error:
            differences.append(f"target report invalid: {local_error}")
        elif actual is not None:
            issue = validate_result(actual, "target")
            if issue:
                differences.append(issue)
            elif actual["status"] != "completed":
                differences.append("timed out")
            elif expected is not None and actual["exit"] != expected["exit"]:
                differences.append("exit")
            elif native is None:
                differences.append("cannot compare without native report")
            actual_exit = actual["exit"] if actual["exit"] is not None else "—"
        else:
            differences.append("missing target result")

        if name in CASES and native is not None:
            for stream in ("stdout", "stderr"):
                filename = f"{name}.{stream}"
                try:
                    expected_bytes = (args.baseline / filename).read_bytes() if args.baseline else (args.report / filename).read_bytes()
                except OSError as error:
                    differences.append(f"missing native {stream}: {error}")
                    continue
                if args.baseline:
                    try:
                        actual_bytes = (args.report / filename).read_bytes()
                    except OSError as error:
                        differences.append(f"missing target {stream}: {error}")
                        continue
                else:
                    actual_bytes = expected_bytes
                if actual_bytes != expected_bytes:
                    differences.append(stream)
        failures += bool(differences)
        result = ", ".join(differences) if differences else "match" if args.baseline else "pass"
        lines.append(f"| `{name}` | {expected_exit} | {actual_exit} | {result} |")
    lines.extend([
        "",
        f"**{len(SUITES) + len(CASES) - failures} matched or passed, {failures} failed.**",
        "",
        "Upstream shell drivers can stop at the first failing check within a group. "
        "Their complete available stdout and stderr are in the job artifact. "
        "The independent CLI cases compare stdout and stderr byte for byte.",
    ])
    if artifact := os.environ.get("JQ_REPORT_ARTIFACT"):
        lines.extend(["", f"[Download stdout, stderr and JSON results]({artifact})"])
    publish("\n".join(lines) + "\n")
    return int(failures != 0)


def publish(markdown):
    print(markdown, end="")
    if summary := os.environ.get("GITHUB_STEP_SUMMARY"):
        with open(summary, "a", encoding="utf-8") as output:
            output.write(markdown)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    modes = parser.add_subparsers(dest="mode", required=True)
    runner = modes.add_parser("collect")
    runner.add_argument("--source", required=True, type=Path)
    runner.add_argument("--binary", required=True, type=Path)
    runner.add_argument("--recarve", type=Path)
    runner.add_argument("--report", required=True, type=Path)
    runner.add_argument("--suite-timeout", type=int, default=180)
    runner.add_argument(
        "--long-suite-instruction-limit",
        type=positive_instruction_limit,
        help=(
            "override RECARVE_INSTRUCTION_LIMIT for mantest, jqtest, and onigtest only"
        ),
    )
    reporter = modes.add_parser("summarize")
    reporter.add_argument("--report", required=True, type=Path)
    reporter.add_argument("--baseline", type=Path)
    args = parser.parse_args()
    if args.mode == "collect":
        collect(args)
        return 0
    return summarize(args)


if __name__ == "__main__":
    raise SystemExit(main())
