"""Replay Apple Silicon file and stream references in isolated Windows trees."""

import argparse
import json
import os
from pathlib import Path
import stat
import subprocess
import sys

from jq_compat import JQ_SHA256
from windows_evidence import artifact, compare_captures, read_object, verify_reference


READ_CASES = (
    "relative", "drive", "mapped", "unicode", "missing", "streams",
)
MUTATION_CASES = (
    "write", "denied", "mkdir", "mkdir-existing", "mkdir-missing-parent",
    "rename-replace", "rename-link", "unlink-link", "unlink",
)
WINDOWS_CASES = (
    "streams-merged", "outside-file", "outside-parent", "mixed-in-forward",
    "mixed-in-reverse", "mixed-out-forward", "mixed-out-reverse",
    "outside-truncate", "rename-over-link", "rename-cross-parent",
)
JQ_GAP = "resource-jq-mapped-gap"


def scenario(key, workspace):
    root = workspace / "root"
    outside = workspace / "outside"
    root.mkdir(parents=True)
    outside.mkdir()
    put = lambda folder, name, data: (folder / name).write_bytes(data)
    if key in ("relative", "drive", "mapped", "unicode"):
        name = "café file.txt" if key == "unicode" else f"{key}.txt"
        data = b"absolute" if key == "drive" else key.encode()
        put(root, name, data)
        path = {"drive": str(root / name), "mapped": f"/{name}"}.get(key, name)
        return ("read", path), {}, None
    if key in ("streams", "streams-merged"):
        return ("streams",), {}, None
    if key == "missing":
        return ("open-result", "/absent.txt"), {}, None
    if key == "write":
        return ("write", "/created.txt"), {"root/created.txt": b"new"}, None
    if key == "denied":
        path = root / "protected.txt"
        put(root, path.name, b"protected")
        path.chmod(stat.S_IREAD)
        try:
            with path.open("r+b"):
                raise ValueError("fixture write permission was not denied by Windows")
        except PermissionError:
            pass
        return ("truncate-result", "/protected.txt"), {"root/protected.txt": b"protected"}, None
    if key in ("mkdir", "mkdir-existing", "mkdir-missing-parent"):
        if key == "mkdir-existing":
            (root / "new-dir").mkdir()
        if key == "mkdir-missing-parent":
            return ("mkdir", "/absent/child"), {"root/absent": None}, None
        return ("mkdir", "/new-dir"), {"root/new-dir": "directory"}, None
    if key in ("rename-replace", "unlink"):
        put(root, "source.txt", b"source")
        put(root, "dest.txt", b"destination")
        if key == "unlink":
            return ("unlink", "/dest.txt"), {"root/dest.txt": None}, None
        return ("rename", "/source.txt", "/dest.txt"), {
            "root/source.txt": None, "root/dest.txt": b"source",
        }, None
    if key in ("rename-over-link", "rename-cross-parent"):
        put(root, "source.txt", b"source")
        checked = {"root/source.txt": None}
        if key == "rename-over-link":
            target = outside / "protected.txt"
            put(outside, target.name, b"protected")
            (root / "dest.txt").symlink_to(target)
            checked["outside/protected.txt"] = b"protected"
            dest = "dest.txt"
        else:
            (root / "subdir").mkdir()
            dest = "subdir/dest.txt"
            put(root, dest, b"destination")
        checked[f"root/{dest}"] = b"source"
        return ("rename", "/source.txt", f"/{dest}"), checked, None
    if key == "rename-link":
        (root / "dangling").symlink_to("missing.txt")
        return ("rename", "/dangling", "/renamed"), {
            "root/dangling": None, "root/renamed": ("link", "missing.txt"),
        }, None
    if key in ("unlink-link", "outside-file", "outside-parent", "outside-truncate"):
        target = outside / "protected.txt"
        put(outside, target.name, b"protected")
        checked = {"outside/protected.txt": b"protected"}
        if key == "outside-parent":
            (root / "linked").symlink_to(outside, target_is_directory=True)
            return ("open-result", "/linked/protected.txt"), checked, b"open=0 errno=13\n"
        (root / "linked").symlink_to(target)
        if key == "outside-file":
            return ("open-result", "/linked"), checked, b"open=0 errno=13\n"
        if key == "outside-truncate":
            return ("truncate-result", "/linked"), checked, b"truncate=-1 errno=13\n"
        checked["root/linked"] = None
        return ("unlink", "/linked"), checked, None
    inside = key.startswith("mixed-in")
    direct = root if inside else outside
    reverse = key.endswith("reverse")
    source = direct if reverse else root
    dest = root if reverse else direct
    put(source, "source.txt", b"source")
    put(dest, "dest.txt", b"destination")
    argv = (("rename", str(source / "source.txt"), "/dest.txt") if reverse else
            ("rename", "/source.txt", str(dest / "dest.txt")))
    checked = {f"{source.name}/source.txt": None if inside else b"source",
               f"{dest.name}/dest.txt": b"source" if inside else b"destination"}
    return argv, checked, None if inside else b"rename=-1 errno=13\n"


def check_state(workspace, expected):
    observed = {}
    for name, value in expected.items():
        path = workspace / name
        if path.is_symlink():
            actual = ("link", os.readlink(path))
        elif path.is_file():
            actual = path.read_bytes()
        elif path.is_dir():
            actual = "directory"
        else:
            actual = None
        observed[name] = {"matches": actual == value, "observed": repr(actual)}
    return observed


def replay(args):
    args.output = args.output.resolve()
    args.output.mkdir(parents=True, exist_ok=False)
    results = {}
    env = os.environ.copy()
    for key in (*READ_CASES, *MUTATION_CASES, *WINDOWS_CASES):
        folder = args.output / f"resource-{key}"
        folder.mkdir()
        record = {"status": "unavailable", "reasons": []}
        results[f"resource-{key}"] = record
        try:
            tree = folder / "tree"
            argv, expected_state, expected_stdout = scenario(key, tree)
            read = key in READ_CASES or key in ("streams-merged", "outside-file", "outside-parent")
            fixture = args.assets / "fixtures" / ("resource_read" if read else "resource_mutation")
            native_case = ("rename-replace" if key.startswith("mixed-in")
                           or key in ("rename-over-link", "rename-cross-parent") else key)
            if key == "streams-merged":
                expected_stdout = b"stdout one\nstderr one\nstdout two\n"
            elif expected_stdout is None:
                ref = read_object(args.assets / "references" / f"resource-{native_case}" / "reference.json")
                verify_reference(args.assets, ref)
                if artifact(args.assets, fixture)["sha256"] != ref["program_sha256"]:
                    raise ValueError("fixture digest differs from native reference")
            root = (tree / "root").resolve()
            env["RECARVE_WINDOWS_ROOT"] = str(root)
            stdout, stderr = folder / "stdout", folder / "stderr"
            with stdout.open("wb") as out, stderr.open("wb") as err:
                status = subprocess.run([str(args.runtime.resolve()), "run", str(fixture.resolve()), *argv],
                                        cwd=root, env=env, stdin=subprocess.DEVNULL, stdout=out,
                                        stderr=subprocess.STDOUT if key == "streams-merged" else err,
                                        timeout=30, check=False).returncode
            captures = {"stdout": stdout, "stderr": stderr}
            if expected_stdout is None:
                reasons = compare_captures(ref, "candidate", captures, status)
            else:
                reasons = [] if (stdout.read_bytes(), stderr.read_bytes(), status) == (
                    expected_stdout, b"", 0) else ["stream or exit differs from contract"]
            state = check_state(tree, expected_state)
            reasons += [f"{name} differs" for name, value in state.items() if not value["matches"]]
            record.update(status="failed" if reasons else "pass", reasons=reasons, exit_status=status,
                          state=state, **{key: artifact(args.output, path)
                                          for key, path in captures.items()})
        except (OSError, ValueError, subprocess.SubprocessError) as error:
            record["reasons"].append(str(error))
    results[JQ_GAP] = replay_jq_gap(args, env)
    report = {"schema_version": 1, "host": "windows", "runtime_revision": args.runtime_revision,
              "cases": results}
    (args.output / "results.json").write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    return int(any(row["status"] != "pass" for row in results.values()))


def replay_jq_gap(args, env):
    folder = args.output / JQ_GAP
    folder.mkdir()
    jq = args.assets.resolve() / "jq-macos-arm64"
    if not jq.is_file() or artifact(jq.parent, jq)["sha256"] != JQ_SHA256:
        return {"status": "unavailable", "reasons": ["missing pinned ARM64 jq"]}
    root = folder / "tree"
    directory = root / "recarve-example"
    directory.mkdir(parents=True)
    (directory / "input.json").write_bytes(b'{"tag":"mapped"}')
    argv = [str(args.runtime.resolve()), "run", str(jq), "-r", ".tag", "/recarve-example/input.json"]
    captures = {label: folder / label for label in ("stdout", "stderr")}
    try:
        with captures["stdout"].open("wb") as out, captures["stderr"].open("wb") as err:
            result = subprocess.run(argv, cwd=root, env=dict(env, RECARVE_WINDOWS_ROOT=str(root)),
                                    stdin=subprocess.DEVNULL, stdout=out, stderr=err, timeout=30)
    except (OSError, subprocess.SubprocessError) as error:
        return {"status": "unavailable", "reasons": [str(error)]}
    passed = (result.returncode, captures["stdout"].read_bytes(), captures["stderr"].read_bytes()) == (
        0, b"mapped\n", b"",
    )
    return {"status": "pass" if passed else "failed",
            "reasons": [] if passed else ["mapped jq invocation differs from expected output"],
            "exit_status": result.returncode,
            **{label: artifact(args.output, path) for label, path in captures.items()}}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--runtime", type=Path, required=True)
    parser.add_argument("--runtime-revision", required=True)
    parser.add_argument("--assets", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    if sys.platform != "win32":
        parser.error("Windows resource replay requires Windows")
    sys.exit(replay(parser.parse_args()))
