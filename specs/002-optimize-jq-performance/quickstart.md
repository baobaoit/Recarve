# Quickstart: Validate jq Performance Improvements

Use this guide for baseline calibration and vendored-candidate diagnostics. Use the frozen manifest to run acceptance and evaluate its artifacts. See [the command contract](contracts/benchmark.md) and [data model](data-model.md).

## Prerequisites

Use x86_64 Windows, Linux or Intel macOS, Python 3.12, Git and Rust 1.90.0. Building Unicorn requires a C compiler, CMake and libclang. Use the same toolchains for both runtime builds. Obtain hash-verified jq 1.8.1 guest and host-native release assets specified in the manifest. Prepare the Apple Silicon reference and compatibility reports for the baseline and candidate revisions.

Acceptance evidence comes from the three GitHub Actions hosts. Local measurements exercise the workflow and help diagnose regressions. Build/download and dataset generation complete before measurement.

## Build two isolated release executables

Use `0daeb898a38c337f36b4de09dc3bedb427ad3c4b` for BASELINE_SHA. For the original vendored candidate, use `c25435d42a776e939d64d562baae0dd337332914` for CANDIDATE_SHA. Substitute the full SHA of any later candidate when evaluating it. Use a workspace with enough space for two separate Unicorn builds.

```text
git -c core.autocrlf=false worktree add --detach ../recarve-baseline BASELINE_SHA
git -c core.autocrlf=false worktree add --detach ../recarve-candidate CANDIDATE_SHA
cargo +1.90.0 build --manifest-path ../recarve-baseline/Cargo.toml --release --locked --target-dir target/jq-benchmark/build-baseline
cargo +1.90.0 build --manifest-path ../recarve-candidate/Cargo.toml --release --locked --target-dir target/jq-benchmark/build-candidate
```

Executable paths are `target/jq-benchmark/build-baseline/release/recarve` and `target/jq-benchmark/build-candidate/release/recarve`, with `.exe` on Windows. Follow the metadata format for the `metadata.json` beside each executable. Keep the candidate commit available in the tooling repository's local Git object database and run the following commands from that repository. [Build metadata](data-model.md#buildmetadata)

Check the resolved `unicorn-engine-sys` package before timing.

```text
cargo +1.90.0 metadata --locked --format-version 1 --manifest-path ../recarve-baseline/Cargo.toml
cargo +1.90.0 metadata --locked --format-version 1 --manifest-path ../recarve-candidate/Cargo.toml
git rev-parse CANDIDATE_SHA:vendor/unicorn-engine-sys-2.1.5
```

Expect a registry package in the baseline and a local package whose manifest is under the candidate's vendor directory. For the original vendored candidate the tree ID is `b92ad70316f5e59cc1047cde4c1a98a78ef93510`. Run the commands using the same Cargo configuration as the builds and record the result with each executable's hash, its own committed lockfile digest and the toolchain identities. [Build identity contract](contracts/benchmark.md#build-identity)

Build metadata records `unicorn_source` from that resolution: the baseline uses registry checksum `685282714d35a6fbfed0ae14d81bb11c91838bc7a165cac778321679a7bb91d8`; the candidate uses the vendor path and tree ID from its full commit. The collector verifies these role identities before accepting samples.

## Calibrate and freeze for acceptance

Generate draft deterministic fixtures, then calibrate separately on each host using that host's native jq and the same pre-change runtime revision. Replace NATIVE_JQ and GUEST_JQ with local verified asset paths and BASELINE with the executable path above.

```text
python benchmarks/jq/generate_inputs.py --manifest benchmarks/jq/draft.json --output target/jq-benchmark/inputs
python scripts/jq_benchmark.py calibrate --manifest benchmarks/jq/draft.json --inputs target/jq-benchmark/inputs --native NATIVE_JQ --baseline BASELINE --guest GUEST_JQ --report target/jq-benchmark/calibration-HOST
python scripts/jq_benchmark.py freeze --manifest benchmarks/jq/draft.json --calibration target/jq-benchmark/calibration-linux --calibration target/jq-benchmark/calibration-windows --calibration target/jq-benchmark/calibration-intel-macos --output benchmarks/jq/manifest.json
```

Transfer reports from all three hosts to the freeze invocation. Confirm all fifteen cases are present, each large native median is at least one second, the original baseline completes with correct outputs and usable peak-memory data, and the full sampling schedule fits the runner budgets. Record the feasibility results before adopting the frozen manifest and commit it with its generator identity. Retain failures by case and host if any check falls short. Use the frozen inputs for qualifying candidate measurements.

An exploratory Linux check with the verified jq 1.8.1 assets and the Recarve build from [run 46449429360](https://github.com/baobaoit/Recarve/actions/runs/46449429360) found that all six initial 10,000-record large inputs took 0.026–0.136 seconds in one native invocation each. All six guest invocations exhausted the draft limit of 20 million instructions. This check used the build-preparation artifact and redirected output to the null device, so it does not qualify as calibration evidence. Re-run with the pinned baseline and file-backed output before choosing draft sizes or limits.

In a separate exploratory Linux run, increasing only the filter workload to 400,000 records took 1.132 seconds natively with file-backed output, but the guest still exhausted 20 million instructions. At 10,000 records and a diagnostic cap of three billion instructions, the guest filter took 10.456 seconds. An increase in record count alone is therefore insufficient under the current cap. These observations are diagnostic only. The committed draft and its limits were left intact for cross-host calibration.

A follow-up Linux trial with the same 400,000 records gave the guest a finite 20 billion instruction cap and kept the 180-second timeout. It timed out after writing 1,618,214 of the native output's 3,344,445 bytes. The same baseline completed the 100-record streaming case in 0.846 seconds at a trial cap of two billion instructions. These results distinguish a case that can complete with a higher cap from a large filter that still violates the time limit at the tested size. They do not qualify for freeze.

The workflow's `filter-probe` mode repeats the 350,000-record filter (34,661,450 bytes) with the pinned baseline on Linux, Windows, and Intel macOS. The diagnostic fixture repeats the value modulo 97 in each record's array to match the earlier Linux input byte for byte. Each invocation processes the complete file through stdin. The probe measures three fresh native processes and one Recarve process, using a diagnostic timeout of 420 seconds and a cap of 50 billion guest instructions for Recarve. The longer timeout lets the probe observe completion if the observed Linux output rate roughly holds. That rate was measured from partial output and may change over the course of a run. Inspect `filter-probe.json` and its captured streams for exact output, exit status, and timing. The probe does not produce a calibration report or change the draft limits.

For a completed, exact-output probe, the filter's projected time in one batch with the baseline standing in for the candidate is `14 × (native median + 2 × baseline time)`. This estimate covers only the filter. A complete projection includes all other cases and runner overhead. If the baseline does not complete in the probe, keep the measured timeout or instruction failure and leave the estimate unset.

To reproduce the checked-in candidate's rolling aggregate comparison on three hosts, substitute the ref that contains the workflow and candidate to measure.

```bash
gh workflow run jq-rolling.yml --ref WORKFLOW_REF -f unicorn_candidate=stock
```

`stock` selects the ordinary locked build, which includes the vendored patch on revisions with the checked-in Cargo override. The `count-hook` and `inline-count` modes apply separate experimental patches on Linux and run the C probe. The rolling workflows report one aggregate invocation per role. Use those outputs, times and memory metrics for diagnostics.

Once T015 is complete, profile the pinned and vendored builds across the frozen processing categories. Compare instruction counting and guest execution with heap, guest-memory, bridge and I/O costs before choosing further changes. Recheck peak RSS on Intel macOS, where the rolling aggregate showed an increase. [Profile and candidate tasks](tasks.md#phase-3-user-story-1---process-json-closer-to-native-speed-priority-p1)

## Collect paired batches

Regenerate input files from the frozen manifest and verify hashes. For each batch, run all three executables sequentially on one runner with equivalent environment and output handling. Substitute CANDIDATE with the candidate executable path.

```text
python benchmarks/jq/generate_inputs.py --manifest benchmarks/jq/manifest.json --output target/jq-benchmark/inputs
python scripts/jq_benchmark.py collect --manifest benchmarks/jq/manifest.json --inputs target/jq-benchmark/inputs --native NATIVE_JQ --baseline BASELINE --candidate CANDIDATE --candidate-ref CANDIDATE_SHA --guest GUEST_JQ --batch A --report target/jq-benchmark/HOST-A
python scripts/jq_benchmark.py collect --manifest benchmarks/jq/manifest.json --inputs target/jq-benchmark/inputs --native NATIVE_JQ --baseline BASELINE --candidate CANDIDATE --candidate-ref CANDIDATE_SHA --guest GUEST_JQ --batch B --report target/jq-benchmark/HOST-B
```

Run both batches on every host. Expected artifacts include raw initial/warm-up/measured samples, exact output captures, identities, and per-process peak-memory metrics for large cases. Every measured sample must pass correctness. Acceptance requires stable batches and all identities/conditions matching the contract. Initial samples describe observed cache state without claiming a cold filesystem cache.

A completed collection also writes `diagnostic.json` with per-case median, p95, time and memory ratios, and the processing geometric mean when coverage is complete. Use the two-batch comparison and compatibility evidence for acceptance.

## Run compatibility and focused checks

```text
cargo fmt --all -- --check
cargo test --locked
python -m unittest discover -s scripts -p "test_*.py"
```

Run `cargo test --release --locked --test unicorn_instruction_count` locally or dispatch the three-host check from the revision that contains it.

```bash
gh workflow run jq-performance.yml --ref WORKFLOW_REF -f mode=unicorn-count
```

Inspect each `jq-unicorn-count-*` artifact for the test log, source and lockfile identity, runner metadata, and vendored Unicorn tree. Expect exact instruction limits, register values and PC, hook hits, and immediate stop before the instruction executes. These probes run outside performance samples.

Run the ARM64 reference and jq compatibility workflows for the exact baseline and candidate revisions. Review nested `qsort`, `atexit` order and termination in the ARM64 replay. Retain reports on every target host and check that each previously passing suite group and independent case still passes.

## Evaluate complete evidence

After transferring the six batch reports and building the compatibility evidence index, evaluate all hosts together.

```text
python scripts/jq_benchmark.py summarize --manifest benchmarks/jq/manifest.json --report target/jq-benchmark/linux-A --report target/jq-benchmark/linux-B --report target/jq-benchmark/windows-A --report target/jq-benchmark/windows-B --report target/jq-benchmark/intel-macos-A --report target/jq-benchmark/intel-macos-B --compatibility target/jq-benchmark/compatibility-index.json --output target/jq-benchmark/comparison
```

Expected result is a complete JSON report and readable summary. Each host in both batches must reach >=2x geometric mean processing speedup, keep each case at or below 1.10 times pre-change elapsed time, keep large-case peak memory within 20%, preserve correctness, and show <=10% median batch drift for every role/case. Report native slowdown and startup added milliseconds separately. Missing, failed or inconclusive evidence exits nonzero.

Compare peak memory within each host using the same metric kind. Linux uses `wait4` peak RSS converted from KiB to bytes. Intel macOS reports peak RSS in bytes directly. Windows uses peak process committed bytes from the Job Object. Keep the initial, warm-up, and measured records and their raw output captures from every attempt. Never retry individual samples or mix a favorable batch from one attempt with a batch from another.

Dispatch acceptance from a workflow revision that contains the frozen manifest. Use the full baseline and candidate commit SHAs and the canonical `manifest_id` from that file.

```bash
gh workflow run jq-performance.yml --ref WORKFLOW_REF -f mode=acceptance -f baseline_ref=BASELINE_SHA -f candidate_ref=CANDIDATE_SHA -f manifest_id=MANIFEST_ID
```

Download the summary and current attempt's batch and compatibility artifacts. Inspect `comparison.json`, `summary.md`, the raw correctness captures and the per-host build metadata. For an unstable result, start another full acceptance run or rerun all jobs, and retain the previous reports. The 360-minute batch budget includes setup, fixture preparation and artifact upload. Check the projected calibration costs before dispatching.

The workflow indexes portable benchmark references from verified host-native captures that match the frozen manifest. For any declared Apple Silicon case, include its pinned raw `.stdout`, `.stderr` and `.exit` captures in `benchmarks/jq/references/`, named by case ID. The compatibility index records the jq release report pairs and their common Apple Silicon reference separately from these benchmark captures.
