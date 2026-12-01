# Implementation Plan: Optimize jq Performance Across x86_64 Hosts

**Branch**: `test` (Git checkout) | **Revised**: 2026-12-01 | **Spec**: [spec.md](spec.md)

**Input**: `specs/002-optimize-jq-performance/spec.md`; Spec Kit feature identifier `002-optimize-jq-performance`.

## Summary

Deliver at least 2x geometric mean processing speedup against pre-change Recarve independently on Windows, Linux and Intel macOS, with existing jq compatibility preserved. The original comparison baseline is `0daeb898a38c337f36b4de09dc3bedb427ad3c4b`. The first candidate with vendored inline instruction counting is `c25435d42a776e939d64d562baae0dd337332914`. Validate the candidate's instruction counting on all three hosts and establish which workload sizes the original baseline can complete within runner budgets. Freeze that workload set from baseline and native evidence before measuring the candidate for acceptance. Use two stable GitHub Actions batches per host to evaluate correctness, startup, processing speed and peak memory.

## Technical Context

**Language/Version**: Rust edition 2024 with pinned Rust 1.90.0 for both comparison builds. Use Python 3.12 for performance tooling and record compiler and target identities on each host.

**Primary Dependencies**: Both roles use `unicorn-engine` 2.1.5 with AArch64 support. The baseline resolves `unicorn-engine-sys` from crates.io. The vendored candidate resolves it from `vendor/unicorn-engine-sys-2.1.5` via Cargo's committed patch configuration. Other runtime dependencies include object 0.41, libc 0.2, libm 0.2 and getrandom 0.3. Use verified upstream jq 1.8.1 assets, Python's standard library, a C toolchain, CMake and libclang.

**Storage**: Versioned manifest and input generator, local generated fixtures, per-batch JSON/Markdown and raw output artifacts. SHA-256 identities; atomic report updates.

**Testing**: Locked Cargo tests and rustfmt; focused Rust regression tests for changed runtime behavior; Python contract/statistics/process-lifecycle tests; existing Apple Silicon native fixtures, Linux replay, and three-host jq compatibility matrix; workflow lint. Acceptance uses optimized distributable builds.

**Target Platform**: GitHub Actions `ubuntu-24.04`, `windows-2025`, `macos-15-intel`, all x86_64. Existing Apple Silicon workflow supplies Darwin behavioral references.

**Project Type**: Existing CLI plus repository benchmark tooling.

**Performance Goals**: Per host and batch, processing speedup geometric mean >=2.0, each case candidate/baseline median <=1.10, larger-case candidate/baseline peak memory <=1.20. Report native slowdown and startup overhead without using aspirational thresholds as a completion gate.

**Constraints**: Existing 64 MiB guest heap, 64 KiB stack and guest-memory limits; same frozen instruction and wall-time limits for both Recarve builds; preserve errno, partial I/O, output ordering and callback behavior. No benchmark-specific behavior in production runtime. Same runner instance for each three-executable comparison; <=10% batch median drift. First large native cases take >=1 second at calibration. Runner timeouts produce incomplete results.

**Scale/Scope**: Three startup cases and twelve processing cases (small/large across six categories), three executables, two batches per host, one initial + three warm-ups + at least ten measured fresh invocations per executable/case. Six batch jobs plus calibration, compatibility and summary jobs. Freeze input identities, sizes and limits before using any candidate measurement for acceptance.

## Constitution Check

*Pre-research gate*: `.specify/memory/constitution.md` is an unfilled template. Example principles are not adopted rules. No constitution violations or missing approvals are inferred. Repository guidance governs module placement, Rust conventions, checked guest-memory access, errno helpers, and fixture comparisons.

*Post-design gate*: Pass. The design keeps the existing runtime entry point and limits, validates normal locked builds and guest behavior with focused probes, and retains failed and incomplete benchmark evidence. The vendored change stays within the existing execution engine and its upstream licensing.

## Project Structure

### Documentation (this feature)

```text
specs/002-optimize-jq-performance/
  spec.md
  plan.md
  tasks.md
  research.md
  data-model.md
  quickstart.md
  contracts/benchmark.md
  checklists/requirements.md
```

### Source Code (repository root)

```text
src/
  executable.rs       # existing invocation and limits
  libsystem.rs        # measured bridge/I/O optimizations
  memory.rs           # measured validation/string changes
  heap.rs             # measured allocation changes
  math.rs             # bridge descriptor integration if needed
scripts/
  jq_compat.py        # retain compatibility interface
  test_jq_compat.py
  jq_benchmark.py     # calibration, freeze and collection
  jq_benchmark_stats.py # diagnostic statistics
  benchmark_process.py # process timing and peak-memory adapters
  test_jq_benchmark.py # manifest and collector contract tests
  test_benchmark_process.py # child lifecycle and metric checks
benchmarks/jq/
  draft.json          # pre-freeze calibration manifest
  manifest.json       # pending frozen workload and asset identities
  generate_inputs.py  # deterministic bounded datasets
  experiments/check-unicorn-count.c
  experiments/unicorn-inline-count.patch
vendor/
  README.md
  unicorn-engine-sys-2.1.5/
.github/workflows/
  jq-performance.yml  # calibration and filter diagnostics, paired matrix pending
  jq-rolling.yml       # exploratory aggregate comparisons
  jq-compatibility.yml
  arm64-reference.yml
  milestone-validation.yml
```

**Structure Decision**: Extend the existing CLI repository. Keep process measurement and statistical evaluation separate. Generate datasets and raw reports under `target/jq-benchmark/` and retain CI artifacts by revision and attempt.

## Phase 0 - Research outcome

[Research](research.md#7-vendored-unicorn-follow-up) records why the candidate uses inline counting, the limits of the current rolling evidence, and how to prove which dependency was built. The draft, process adapters, calibration, freeze, collection, role-specific lockfile check and single-batch statistics are in the repository. Their outstanding verification is tracked in [tasks.md](tasks.md). The frozen manifest, final summarizer and acceptance workflow are outstanding. The recorded calibration and filter probe show that workload feasibility is still the gate for formal comparisons.

## Phase 1 - Design and implementation sequence

1. **Verify the inputs to measurement (T001, T009–T013, T016).** Confirm asset hashes and baseline build metadata against retained reports. Complete collector tests through its normal entry point using distinct valid lockfiles, all six role orders, identical frozen limits for both Recarve builds, exact results and retained failures. Validate partial and complete report shapes and exercise the smoke lifecycle. Finish calibration and freeze validation using raw evidence.
2. **Check the vendored counter (T022, T031–T032).** Record which Unicorn source Cargo resolved for each locked release build and validate it against the revision being measured. Exercise exact limits, repeated starts, transitions to and from unlimited Unicorn execution, bounded hooks and immediate stops through the ordinary dependency on each target host. Replay existing native nested `qsort` and `atexit` fixtures and compare the jq compatibility reports for the two revisions. This correctness work can run while calibration is open.
3. **Resolve baseline feasibility (T015).** Use only host-native jq and the original pre-change runtime to choose draft workload parameters. For each large case measure native median and baseline completion with fixed limits, exact output and a valid peak-memory metric. Check the projected time for all 15 cases against actual runner budgets. Freeze only after Linux, Windows and Intel macOS reports qualify. Preserve the failing cases and estimates if current workloads cannot fit, so a change to the specification would be an explicit decision.
4. **Write the final readers and workflows (T024, T026, T028–T033).** Complete startup distributions, two-batch validation, compatibility indexing and `summarize` with synthetic evidence while T015 is open. Have CI fetch explicit baseline and candidate SHAs, build the locked executables once per host, and use the same executable bytes and metadata for both batch jobs on that host. Always retain per-attempt artifacts and evaluate missing evidence as inconclusive. Keep the existing calibration mode separate.
5. **Measure the vendored build and select further work (T017–T021, T023, T025, T027).** After freeze, run paired processing and startup measurements. Inspect the Intel macOS peak-memory ratio and profile across all remaining categories. Use baseline and vendored-candidate profiles to distinguish costs already reduced by inline counting from residual guest execution, heap, memory, dispatch, I/O and startup costs. Pursue the changes the profiles justify. Recheck the frozen workload and compatibility with each retained revision.
6. **Evaluate the final revision (T034–T037).** Run the two complete batches on each host against the immutable baseline. Verify all cases, output comparisons, memory metrics, stability and compatibility before evaluating the acceptance gates. Report every failed or inconclusive result and show progress toward native speed separately.

## Validation design

- The ordinary locked release dependency must match the existing Unicorn instruction-count probe's results for PC, register values, hit counts and immediate stops. Use Recarve's native-reference fixtures for Darwin callback ordering, nested bridge return behavior and termination. Keep all probes outside timed samples.
- Build identity checks distinguish a registry copy from the committed vendored source. Verify resolved dependency, role-specific lockfile, full revision, toolchain and executable hash. See [the build identity contract](contracts/benchmark.md#build-identity).

- Heap regressions cover split/coalesce, fragmentation and reuse, zero-size allocation, exhaustion and realloc failure preservation.
- Memory fixtures cover NUL/mismatch before inaccessible pages, zero-length inputs, permissions, overflow, overlap and scan limits. Compare return values and diagnostics against existing native behavior.
- Dispatch fixtures include nested qsort callbacks, math ABI, invalid bridge slots and guest termination. I/O fixtures include short writes, stream closure, errno and ordering.
- Harness tests use controlled child programs for timing/memory/lifecycle behavior and synthetic reports for exact boundary gates. Cover 2.0 speedup, 1.10 time ratio, 1.20 memory ratio, 10% drift, duplicate/missing samples, shuffled case order, mismatched manifests, partial reports and invalid asset hashes.
- Full end-to-end scenarios and proposed commands are in [quickstart.md](quickstart.md). Interface and statistical rules are in [contracts/benchmark.md](contracts/benchmark.md).

## Risks and handling

- A native-second workload can be extremely slow under emulation. Check each native median, original baseline completion and the total job budget before freeze. Preserve evidence for any category that cannot fit the full design.
- Shared runner images and CPU models vary. Record identities, compare paired executions in one instance, and require stable batches. Preserve unsuccessful attempts rather than selecting favorable samples.
- Memory metrics differ by OS. Compare only identical per-host metric kinds. Never aggregate resident and committed bytes into one cross-platform memory statistic.
- The rolling candidate's aggregate was faster on all three hosts. Intel macOS peak RSS rose about 25.5% in that single run. Treat it as a case to investigate in repeated measurements before accepting the candidate. Two complete paired batches determine whether the speed and memory gates pass.
- Optional release tuning is evaluated independently with recorded flags and standard distributable builds. Avoid target-cpu=native settings that would make published executables host-specific.

## Complexity Tracking

No constitution violations requiring exceptions. New platform-specific process code is limited to exact timing, lifetime control and peak-memory collection required by FR-010. The implementation should use small typed helpers and existing module boundaries rather than a new runtime abstraction layer.
