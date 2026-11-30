# Quickstart: Validate jq Performance Improvements

This guide describes the proposed interfaces after implementation. Planning alone does not create the benchmark commands or demonstrate a speedup. See [the command contract](contracts/benchmark.md) and [data model](data-model.md).

## Prerequisites

Use x86_64 Windows, Linux or Intel macOS, Python 3.12, Git and a recorded Rust toolchain supporting edition 2024. Building Unicorn requires a C compiler, CMake and libclang. Use the same toolchains for both runtime builds. Obtain hash-verified jq 1.8.1 guest and host-native release assets specified in the manifest. Prepare the existing Apple Silicon reference and compatibility reports for the baseline and candidate revisions.

Acceptance evidence comes from the three GitHub Actions hosts. Local measurements exercise the workflow and help diagnose regressions. Build/download and dataset generation complete before measurement.

## Build two isolated release executables

Freeze BASELINE_SHA before runtime optimization begins and CANDIDATE_SHA before acceptance. In these shell-neutral commands, substitute full immutable revision values and the recorded Rust toolchain version for uppercase tokens. Use a workspace with enough space for two separate Unicorn builds.

```text
git worktree add --detach ../recarve-baseline BASELINE_SHA
git worktree add --detach ../recarve-candidate CANDIDATE_SHA
cargo +RUST_VERSION build --manifest-path ../recarve-baseline/Cargo.toml --release --locked --target-dir target/jq-benchmark/build-baseline
cargo +RUST_VERSION build --manifest-path ../recarve-candidate/Cargo.toml --release --locked --target-dir target/jq-benchmark/build-candidate
```

Executable paths are `target/jq-benchmark/build-baseline/release/recarve` and `target/jq-benchmark/build-candidate/release/recarve`, with `.exe` on Windows. Hash both files and record revision, toolchain, profile and lockfile identities in collection metadata. Use a working directory at the tooling candidate checkout for the following commands.

## Calibrate and freeze before optimization

Generate draft deterministic fixtures, then calibrate separately on each host using that host's native jq and the same pre-change runtime revision. Replace NATIVE_JQ and GUEST_JQ with local verified asset paths and BASELINE with the executable path above.

```text
python benchmarks/jq/generate_inputs.py --manifest benchmarks/jq/draft.json --output target/jq-benchmark/inputs
python scripts/jq_benchmark.py calibrate --manifest benchmarks/jq/draft.json --inputs target/jq-benchmark/inputs --native NATIVE_JQ --baseline BASELINE --guest GUEST_JQ --report target/jq-benchmark/calibration-HOST
python scripts/jq_benchmark.py freeze --manifest benchmarks/jq/draft.json --calibration target/jq-benchmark/calibration-linux --calibration target/jq-benchmark/calibration-windows --calibration target/jq-benchmark/calibration-intel-macos --output benchmarks/jq/manifest.json
```

The draft is a calibration input prepared during implementation. Transfer reports from all three hosts to the freeze invocation. Expected result is all fifteen cases present, large native calibration medians >=1 second, baseline completion with correct results, feasible full-run budgets, and a frozen manifest identity. Commit the finalized manifest and generator. Only then begin runtime optimization and profiles. If calibration fails, retain failure evidence and resolve dataset/limit feasibility before freezing; do not discard categories.

An exploratory Linux check with the verified jq 1.8.1 assets and the Recarve build from [run 46449429360](https://github.com/baobaoit/Recarve/actions/runs/46449429360) found that all six initial 10,000-record large inputs took 0.026–0.136 seconds in one native invocation each. All six guest invocations exhausted the draft limit of 20 million instructions. This check used the build-preparation artifact and redirected output to the null device, so it does not qualify as calibration evidence. Re-run with the pinned baseline and file-backed output before choosing draft sizes or limits.

In a separate exploratory Linux run, increasing only the filter workload to 400,000 records took 1.132 seconds natively with file-backed output, but the guest still exhausted 20 million instructions. At 10,000 records and a diagnostic cap of three billion instructions, the guest filter took 10.456 seconds. An increase in record count alone is therefore insufficient under the current cap. These observations are diagnostic only. The committed draft and its limits were left intact for cross-host calibration.

## Collect paired batches

Regenerate input files from the frozen manifest and verify hashes. For each batch, run all three executables sequentially on one runner with equivalent environment and output handling. Substitute CANDIDATE with the candidate executable path.

```text
python benchmarks/jq/generate_inputs.py --manifest benchmarks/jq/manifest.json --output target/jq-benchmark/inputs
python scripts/jq_benchmark.py collect --manifest benchmarks/jq/manifest.json --inputs target/jq-benchmark/inputs --native NATIVE_JQ --baseline BASELINE --candidate CANDIDATE --guest GUEST_JQ --batch A --report target/jq-benchmark/HOST-A
python scripts/jq_benchmark.py collect --manifest benchmarks/jq/manifest.json --inputs target/jq-benchmark/inputs --native NATIVE_JQ --baseline BASELINE --candidate CANDIDATE --guest GUEST_JQ --batch B --report target/jq-benchmark/HOST-B
```

Run both batches on every host. Expected artifacts include raw initial/warm-up/measured samples, exact output captures, identities, and per-process peak-memory metrics for large cases. Every measured sample must pass correctness. Acceptance requires stable batches and all identities/conditions matching the contract. Initial samples describe observed cache state without claiming a cold filesystem cache.

## Run compatibility and focused checks

```text
cargo fmt --all -- --check
cargo test --locked
python -m unittest discover -s scripts -p "test_*.py"
```

Run the existing ARM64 reference and jq compatibility workflows for baseline and candidate revisions. Retain report artifacts for every host. The candidate must preserve every previously passing suite group and independent case, plus all benchmark-specific comparisons. Native fixtures exercise whichever runtime behavior was optimized.

## Evaluate complete evidence

After transferring the six batch reports and building the compatibility evidence index, evaluate all hosts together.

```text
python scripts/jq_benchmark.py summarize --manifest benchmarks/jq/manifest.json --report target/jq-benchmark/linux-A --report target/jq-benchmark/linux-B --report target/jq-benchmark/windows-A --report target/jq-benchmark/windows-B --report target/jq-benchmark/intel-macos-A --report target/jq-benchmark/intel-macos-B --compatibility target/jq-benchmark/compatibility-index.json --output target/jq-benchmark/comparison
```

Expected result is a complete JSON report and readable summary. Each host in both batches must reach >=2x geometric mean processing speedup, keep each case at or below 1.10 times pre-change elapsed time, keep large-case peak memory within 20%, preserve correctness, and show <=10% median batch drift for every role/case. Report native slowdown and startup added milliseconds separately. Missing, failed or inconclusive evidence exits nonzero.

For CI acceptance, dispatch the proposed jq-performance workflow with frozen baseline/candidate revision and manifest inputs. Download all artifacts and inspect `comparison.json` and `summary.md`. Unstable results require new complete paired measurements for that host, with previous attempts retained. Finishing a workflow successfully is insufficient if the performance summary does not pass every acceptance gate.
