"""Run the jq 1.8.1 release suites and compare Recarve to the native baseline."""

import argparse
import hashlib
import json
import os
from pathlib import Path
import platform
import signal
import subprocess
import time

SUITES = (
    "mantest", "jqtest", "shtest", "utf8test", "base64test", "uritest",
    "optionaltest", "onigtest", "manonigtest",
)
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


def collect(args):
    root = args.source.resolve()
    report = args.report.resolve()
    report.mkdir(parents=True, exist_ok=True)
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
    for name in SUITES:
        results["results"][name] = run(
            [bash, "--posix", *(["-x"] if name == "shtest" else []), f"./tests/{name}"], root, env, b"", report, name, args.suite_timeout,
        )
    for name, (options, stdin) in CASES.items():
        command = [str(args.recarve.resolve()), "run", str(binary)] if args.recarve else [str(binary)]
        results["results"][name] = run(
            command + options, root, env, stdin, report, name, min(args.suite_timeout, 60),
        )
    (report / "results.json").write_text(json.dumps(results, indent=2) + "\n", encoding="utf-8")


def summarize(args):
    results_path = args.report / "results.json"
    if not results_path.is_file():
        publish("## jq compatibility\n\nThe job stopped before collecting jq results. See the job log.\n")
        return 1
    local = json.loads(results_path.read_text(encoding="utf-8"))
    native = local
    if args.baseline:
        native = json.loads((args.baseline / "results.json").read_text(encoding="utf-8"))
        for field in ("binary_sha256", "suite_commit"):
            if native[field] != local[field]:
                raise SystemExit(f"Baseline and target disagree on {field}")
    lines = [
        f"## jq compatibility · {local['runner']}",
        "",
        f"jq source: `{local['suite_commit']}`  ",
        f"Mach-O SHA-256: `{local['binary_sha256']}`",
        "",
        "| Group or case | Native exit | Observed exit | Result |",
        "| --- | --- | --- | --- |",
    ]
    failures = 0
    for name in (*SUITES, *CASES):
        expected = native["results"][name]
        actual = local["results"][name]
        differences = []
        expected_native_exit = {"compile-error": 3, "exit-status": 7}.get(name, 0)
        if expected["status"] != "completed" or expected["exit"] != expected_native_exit:
            differences.append("native baseline failed")
        if actual["status"] != "completed":
            differences.append(actual["status"])
        elif actual["exit"] != expected["exit"]:
            differences.append("exit")
        if args.baseline and name in CASES:
            for stream in ("stdout", "stderr"):
                filename = f"{name}.{stream}"
                if (args.report / filename).read_bytes() != (args.baseline / filename).read_bytes():
                    differences.append(stream)
        failures += bool(differences)
        result = ", ".join(differences) if differences else "match" if args.baseline else "pass"
        lines.append(f"| `{name}` | {expected['exit']} | {actual['exit']} | {result} |")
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
