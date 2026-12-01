# Quickstart: Validate jq Performance Improvements

This guide documents the benchmark commands and the evidence required to evaluate a speedup. See [the command contract](contracts/benchmark.md) and [data model](data-model.md).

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

Executable paths are `target/jq-benchmark/build-baseline/release/recarve` and `target/jq-benchmark/build-candidate/release/recarve`, with `.exe` on Windows. Hash both files and record revision, toolchain, profile and lockfile identities in collection metadata. Keep the full candidate commit available in the local Git object database. Use its SHA as `CANDIDATE_SHA` and run the following commands from the tooling candidate checkout.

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

A follow-up Linux trial with the same 400,000 records gave the guest a finite 20 billion instruction cap and kept the 180-second timeout. It timed out after writing 1,618,214 of the native output's 3,344,445 bytes. The same baseline completed the 100-record streaming case in 0.846 seconds at a trial cap of two billion instructions. These results distinguish a case that can complete with a higher cap from a large filter that still violates the time limit at the tested size. They do not qualify for freeze.

The workflow's `filter-probe` mode repeats the 350,000-record filter (34,661,450 bytes) with the pinned baseline on Linux, Windows, and Intel macOS. The diagnostic fixture repeats the value modulo 97 in each record's array to match the earlier Linux input byte for byte. Each invocation processes the complete file through stdin. The probe measures three fresh native processes and one Recarve process, using a diagnostic timeout of 420 seconds and a cap of 50 billion guest instructions for Recarve. The longer timeout lets the probe observe completion if the observed Linux output rate roughly holds. That rate was measured from partial output and may change over the course of a run. Inspect `filter-probe.json` and its captured streams for exact output, exit status, and timing. The probe does not produce a calibration report or change the draft limits.

For a completed, exact-output probe, the filter's projected time in one batch with the baseline standing in for the candidate is `14 × (native median + 2 × baseline time)`. This estimate covers only the filter. A complete projection includes all other cases and runner overhead. If the baseline does not complete in the probe, keep the measured timeout or instruction failure and leave the estimate unset.

Run a rolling Linux comparison of an experimental Unicorn instruction counter with the 600,000-record aggregate.

```bash
gh workflow run jq-rolling.yml --ref test -f unicorn_candidate=inline-count
```

Choose `count-hook` to test the shorter callback path, `inline-count` to test counting in translated ARM64 code, or `stock` to build the candidate from the repository's normal locked dependencies. Each experimental build checks instruction limits and bounded callbacks before running a single complete aggregate process per role on the same runner. Compare exact output and memory alongside time. Treat results from this workflow as diagnostics until the paired acceptance batches are available.

Once T015 is complete, use T017 profiles to decide which runtime changes to try. Inspect allocator scans and guest memory range validation first for the large filter. Compare their measured share against guest execution, bridge dispatch, and output writes. If scans dominate, evaluate free span tracking (T018) or reuse of mapping metadata within one operation (T019) independently. If output writes or dispatch dominate, evaluate their corresponding candidates (T021 or T020). Keep each candidate only after it matches the reference output and improves the frozen workloads within the memory and regression limits.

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

Run the existing ARM64 reference and jq compatibility workflows for baseline and candidate revisions. Retain report artifacts for every host. The candidate must preserve every previously passing suite group and independent case, plus all benchmark-specific comparisons. Native fixtures exercise whichever runtime behavior was optimized.

## Evaluate complete evidence

After transferring the six batch reports and building the compatibility evidence index, evaluate all hosts together.

```text
python scripts/jq_benchmark.py summarize --manifest benchmarks/jq/manifest.json --report target/jq-benchmark/linux-A --report target/jq-benchmark/linux-B --report target/jq-benchmark/windows-A --report target/jq-benchmark/windows-B --report target/jq-benchmark/intel-macos-A --report target/jq-benchmark/intel-macos-B --compatibility target/jq-benchmark/compatibility-index.json --output target/jq-benchmark/comparison
```

Expected result is a complete JSON report and readable summary. Each host in both batches must reach >=2x geometric mean processing speedup, keep each case at or below 1.10 times pre-change elapsed time, keep large-case peak memory within 20%, preserve correctness, and show <=10% median batch drift for every role/case. Report native slowdown and startup added milliseconds separately. Missing, failed or inconclusive evidence exits nonzero.

For CI acceptance, dispatch the proposed jq-performance workflow with frozen baseline/candidate revision and manifest inputs. Download all artifacts and inspect `comparison.json` and `summary.md`. Unstable results require new complete paired measurements for that host, with previous attempts retained. Finishing a workflow successfully is insufficient if the performance summary does not pass every acceptance gate.
