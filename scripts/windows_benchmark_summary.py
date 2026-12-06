"""Evaluate independent Windows benchmark batches."""

from collections import defaultdict
import shutil
from statistics import median
import sys

from windows_benchmark import (
    BOUNDARY, METRIC, cases_by_id, load_manifest, rounds, sample_passes, write_json,
)
from windows_evidence import (
    EvidenceError, artifact, compare_captures, read_object, required_int, verify_artifact, verify_trial,
)


def unstable(observed):
    low, high = sorted(observed)
    return high * 10 > low * 11


def repeatable_improvement(control, candidate):
    noise = max(abs(control[0] - control[1]), abs(candidate[0] - candidate[1]))
    return all(left - right > noise for left, right in zip(control, candidate, strict=True))


def batch_validate(folder, batch, label, manifest, cases):
    if (batch.get("schema_version") != 1 or batch.get("manifest_id") != manifest["manifest_id"]
            or batch.get("batch") != label or batch.get("memory_metric") != METRIC
            or batch.get("timing_boundary") != BOUNDARY
            or batch.get("status") not in ("complete", "incomplete", "failed")):
        raise EvidenceError(f"{label}: incompatible batch identity or metric")
    build_roles = cases_by_id(batch["builds"], "role")
    runtime_roles = ("control",) if batch["kind"] == "baseline" else ("control", "candidate")
    if batch["kind"] not in ("baseline", "isolated", "integrated"):
        raise EvidenceError(f"{label}: unknown collection kind")
    expected_roles = set(runtime_roles)
    if any(case.get("native_jq_args") is not None for case in cases.values()):
        expected_roles.add("native_jq")
    if build_roles.keys() != expected_roles:
        raise EvidenceError(f"{label}: build roles differ from manifest")
    if (batch["kind"] != "isolated"
            and build_roles["control"].get("source_revision") != manifest["baseline_revision"]):
        raise EvidenceError(f"{label}: wrong immutable control")
    if batch["kind"] != "baseline" and (build_roles["control"].get("source_revision")
                                       == build_roles["candidate"].get("source_revision")):
        raise EvidenceError(f"{label}: candidate and control use the same revision")

    samples = batch["samples"]
    windows = batch["host"]
    if windows.get("platform") != "Windows" or windows.get("architecture", "").lower() not in ("amd64", "x86_64"):
        raise EvidenceError(f"{label}: Windows x86_64 evidence required")
    resolution = required_int(windows, "clock_resolution_ns", minimum=1)
    policy = manifest["sample_policy"]
    expected = []
    for key, case in cases.items():
        roles = (*runtime_roles, "native_jq") if case.get("native_jq_args") is not None else runtime_roles
        if "native_jq" in roles:
            native_hash = case["program"]["native_windows_binary"]["sha256"]
            if build_roles["native_jq"].get("binary_sha256") != native_hash:
                raise EvidenceError(f"{label}: native jq identity differs from case {key}")
        for phase, count in (("initial", 1), ("warmup", policy["warmups_per_role"]),
                             ("measured", policy["samples_per_role"])):
            for number, order in enumerate(rounds(roles, label, count)):
                expected.extend((key, role, phase, number) for role in order)
    observed = [tuple(row.get(field) for field in ("case_id", "role", "phase", "round")) for row in samples]
    if expected[:len(observed)] != observed or len(observed) > len(expected):
        raise EvidenceError(f"{label}: samples are duplicated, unexpected, or out of schedule")
    missing = len(expected) - len(observed)
    failures = defaultdict(list)
    measured = defaultdict(list)
    for sequence, row in enumerate(samples):
        key, role = row["case_id"], row["role"]
        status = "incomplete"
        try:
            if row.get("sequence") != sequence:
                raise EvidenceError("invalid sequence number")
            if row.get("execution") in ("timeout", "instruction_limit"):
                status = "failed"
                raise EvidenceError(row.get("reason") or row["execution"])
            if row.get("execution") != "exited":
                raise EvidenceError(row.get("reason") or "invocation did not exit")
            captures = {channel: verify_artifact(folder, row[channel]) for channel in ("stdout", "stderr")}
            required_int(row, "exit_status")
            reasons = compare_captures(cases[key]["reference"], role, captures, row["exit_status"])
            if reasons or row.get("correctness") == "failed":
                status = "failed"
                raise EvidenceError(", ".join(reasons) or row.get("reason") or "incorrect observation")
            if not sample_passes(row):
                raise EvidenceError(row.get("reason") or "unusable observation")
            if row["duration_ns"] <= resolution:
                raise EvidenceError("elapsed time is within clock resolution")
            if row["phase"] == "measured":
                measured[key, role].append((row["duration_ns"], row["peak_memory_bytes"]))
        except (OSError, ValueError) as error:
            failures[key, role].append((status, f"sample {sequence}: {error}"))
    return missing, failures, measured


def evaluate(manifest, cases, batches, batch_inputs):
    results, comparisons = [], []
    statuses = set()
    amounts = {}
    kind = batches[0]["kind"]
    target_wins = set()
    for index, data in enumerate(batch_inputs):
        missing, failures, observed = data
        label = "AB"[index]
        if missing or batches[index]["status"] == "incomplete":
            statuses.add("incomplete")
        if batches[index]["status"] == "failed" and not failures:
            statuses.add("failed")
        for key, case in cases.items():
            roles = ["control"] if kind == "baseline" else ["control", "candidate"]
            if case.get("native_jq_args") is not None:
                roles.append("native_jq")
            for role in roles:
                values = observed.get((key, role), [])
                issues = failures.get((key, role), [])
                reasons = [reason for _, reason in issues]
                states = {state for state, _ in issues}
                state = next((state for state in ("failed", "incomplete") if state in states), "pass")
                if len(values) != manifest["sample_policy"]["samples_per_role"] and not reasons:
                    state, reasons = "incomplete", ["missing measured observations"]
                elapsed, memory = (map(median, zip(*values)) if state == "pass" else (None, None))
                if state == "pass":
                    amounts[key, label, role] = (elapsed, memory)
                else:
                    statuses.add(state)
                throughput = case["work"]["units"] * 1e9 / elapsed if elapsed and case.get("work") else None
                results.append(dict(case_id=key, category=case["category"], batch=label, role=role,
                                    median_duration_ns=elapsed, median_peak_memory_bytes=memory,
                                    throughput_per_second=throughput, status=state, reasons=reasons))

    for key, case in cases.items():
        drift = {}
        for role in ("control", "candidate", "native_jq"):
            values = [amounts.get((key, label, role)) for label in "AB"]
            if all(values):
                low, high = sorted(value[0] for value in values)
                drift[role] = high / low - 1
                if unstable((low, high)):
                    statuses.add("unstable")
                    for row in results:
                        if row["case_id"] == key and row["role"] == role:
                            row["status"] = "unstable"
                            row["reasons"].append("elapsed median drift exceeds 10%")
        wins = [False, False]
        if kind != "baseline" and all((key, label, role) in amounts
                                      for label in "AB" for role in ("control", "candidate")):
            wins = [repeatable_improvement(
                tuple(amounts[key, label, "control"][i] for label in "AB"),
                tuple(amounts[key, label, "candidate"][i] for label in "AB"))
                for i in (0, 1)]
            if wins[0]:
                target_wins.add(key)
        for label in "AB":
            control, candidate, native = (amounts.get((key, label, role))
                                          for role in ("control", "candidate", "native_jq"))
            if control and candidate and (candidate[0] * 10 > control[0] * 11
                                          or candidate[1] * 10 > control[1] * 12):
                statuses.add("failed")
                for row in results:
                    if (row["case_id"], row["batch"], row["role"]) == (key, label, "candidate"):
                        row["status"] = "failed"
                        row["reasons"].append("regression exceeds the case limit")
            runtime = candidate if kind != "baseline" else control
            comparisons.append(dict(
                case_id=key, batch=label, candidate_time_ratio=candidate[0] / control[0] if control and candidate else None,
                candidate_memory_ratio=candidate[1] / control[1] if control and candidate else None,
                startup_added_ns_vs_native=runtime[0] - native[0] if runtime and native and case["category"] == "startup" else None,
                processing_slowdown_vs_native=runtime[0] / native[0] if runtime and native and case["category"] == "processing" else None,
                timing_drift_by_role=drift, elapsed_repeatable_improvement=wins[0],
                memory_repeatable_improvement=wins[1],
            ))
    return statuses, results, comparisons, target_wins


def summarize(args):
    manifest, cases = load_manifest(args.manifest, "frozen")
    sources = (args.batch_a, args.batch_b)
    batches = [read_object(folder / "batch.json") for folder in sources]
    a, b = batches
    for key in ("manifest_id", "attempt_id", "kind", "builds", "timing_boundary"):
        if a.get(key) != b.get(key):
            raise EvidenceError(f"batch pair differs in {key}")
    for key in ("id", "platform", "architecture", "os_build", "cpu", "logical_cpus",
                "ram_bytes", "environment", "conditions"):
        if a["host"].get(key) != b["host"].get(key):
            raise EvidenceError(f"batch pair differs in host {key}")
    inspected = [batch_validate(folder, batch, label, manifest, cases)
                 for folder, batch, label in zip(sources, batches, "AB", strict=True)]
    statuses, results, comparisons, _ = evaluate(manifest, cases, batches, inspected)
    reasons = []
    evidence = read_object(args.evidence) if args.evidence else {}
    kind = a["kind"]
    isolated = None
    trial_artifacts = []
    if kind == "isolated":
        trials = [trial for trial in evidence.get("trials", []) if trial.get("id") == args.trial]
        try:
            if not args.trial or len(trials) != 1 or not trials[0].get("diagnostic_artifacts"):
                raise EvidenceError("isolated trial identity or diagnostic evidence missing")
            trial = trials[0]
            build_roles = cases_by_id(a["builds"], "role")
            for role in ("control", "candidate"):
                if trial.get(f"{role}_revision") != build_roles[role]["source_revision"]:
                    raise EvidenceError(f"trial {role} revision differs from batch")
            trial_artifacts = verify_trial(args.evidence.parent, trial, cases)
            isolated = trial
        except EvidenceError as error:
            statuses.add("incomplete")
            reasons.append(str(error))
        if isolated and not any(row["case_id"] in isolated["target_case_ids"] and (
                row["elapsed_repeatable_improvement"] or row["memory_repeatable_improvement"])
                for row in comparisons):
            statuses.add("failed")
            reasons.append("no repeatable targeted gain")
    if kind == "integrated":
        # Until the independent compatibility inventory evaluator is available,
        # an integrated report must fail closed.
        statuses.add("incomplete")
        reasons.append("integrated compatibility and target-set validation pending")
    status = next((item for item in ("unstable", "failed", "incomplete") if item in statuses), "pass")
    args.output.mkdir(parents=True, exist_ok=False)
    copied = []
    for label, folder in zip("AB", sources, strict=True):
        target = args.output / label
        shutil.copytree(folder, target)
        copied.append(artifact(args.output, target / "batch.json"))
    if isolated:
        copied_trial = {}
        for record in trial_artifacts:
            source = verify_artifact(args.evidence.parent, record)
            target = args.output / "evidence" / record["path"]
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(source, target)
            copied_trial[record["path"]] = artifact(args.output, target)
        comparison = isolated.get("comparison_artifact")
        isolated = dict(
            isolated,
            diagnostic_artifacts=[copied_trial[record["path"]] for record in isolated["diagnostic_artifacts"]],
            comparison_artifact=copied_trial[comparison["path"]] if comparison else None,
        )
    report_trials = [isolated] if isolated else evidence.get("trials", [])
    output = dict(schema_version=1, manifest_id=manifest["manifest_id"], attempt_id=a["attempt_id"],
                  kind=kind, status=status, batch_reports=copied, case_results=results,
                  comparisons=comparisons, compatibility_inventory=None, performance_targets=None,
                  compatibility_evidence=evidence.get("compatibility_evidence", []),
                  trials=report_trials, reproduction=sys.argv)
    write_json(args.output / "comparison.json", output)
    lines = [f"# Windows runtime comparison ({status})", "",
             "[Batch A](A/batch.json) · [Batch B](B/batch.json) · [Comparison report](comparison.json)",
             "", *reasons]
    categories = ("startup", "processing", "allocation", "compute")
    for category in categories:
        lines += ["", f"## {category.title()}", ""]
        for row in results:
            if row["category"] == category:
                lines.append(f"- {row['case_id']} {row['batch']} {row['role']}: "
                             f"{row['status']}, {row['median_duration_ns']} ns, "
                             f"{row['median_peak_memory_bytes']} peak committed bytes")
                for reason in row["reasons"]:
                    lines.append(f"  - {reason}")
        for row in comparisons:
            if cases[row["case_id"]]["category"] != category:
                continue
            name = f"{row['case_id']} batch {row['batch']}"
            if row["startup_added_ns_vs_native"] is not None:
                lines.append(f"- {name} added {row['startup_added_ns_vs_native']:g} ns versus native jq.")
            if row["processing_slowdown_vs_native"] is not None:
                lines.append(f"- {name} took {row['processing_slowdown_vs_native']:.3f}× native jq time.")
    (args.output / "summary.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    return int(status != "pass")
