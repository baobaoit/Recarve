# Implementation Plan: Optimize jq Performance Across x86_64 Hosts

**Branch**: `test` (current checkout) | **Date**: 2026-11-30 | **Spec**: [spec.md](spec.md)

**Input**: `specs/002-optimize-jq-performance/spec.md`; Spec Kit feature identifier `002-optimize-jq-performance`.

## Summary

Deliver at least 2x geometric mean processing speedup against pre-change Recarve independently on Windows, Linux and Intel macOS, with existing jq compatibility preserved. First establish deterministic workloads, immutable baseline identities and paired native/baseline/candidate measurements. Use profiles to select improvements to heap allocation, guest-memory operations, bridge dispatch and I/O copies. Acceptance comes from two stable GitHub Actions batches per host. Native-speed goals remain reported longer-term goals.

## Technical Context

**Language/Version**: Rust edition 2024; Python 3.12 for performance tooling. Resolve and record one exact stable Rust version at baseline freeze and use it for both builds.

**Primary Dependencies**: Existing locked Unicorn 2.1.5, object 0.41, libc 0.2, libm 0.2 and getrandom 0.3. Python standard library for orchestration and platform process adapters. jq 1.8.1 verified upstream assets. C toolchain, CMake and libclang remain build prerequisites.

**Storage**: Versioned manifest and input generator, local generated fixtures, per-batch JSON/Markdown and raw output artifacts. SHA-256 identities; atomic report updates.

**Testing**: Locked Cargo tests and rustfmt; focused Rust regression tests for changed runtime behavior; Python contract/statistics/process-lifecycle tests; existing Apple Silicon native fixtures, Linux replay, and three-host jq compatibility matrix; workflow lint. Acceptance uses optimized distributable builds.

**Target Platform**: GitHub Actions `ubuntu-24.04`, `windows-2025`, `macos-15-intel`, all x86_64. Existing Apple Silicon workflow supplies Darwin behavioral references.

**Project Type**: Existing CLI plus repository benchmark tooling.

**Performance Goals**: Per host and batch, processing speedup geometric mean >=2.0, each case candidate/baseline median <=1.10, larger-case candidate/baseline peak memory <=1.20. Report native slowdown and startup overhead without using aspirational thresholds as a completion gate.

**Constraints**: Existing 64 MiB guest heap, 64 KiB stack and guest-memory limits; same frozen instruction and wall-time limits for both Recarve builds; preserve errno, partial I/O, output ordering and callback behavior. No benchmark-specific behavior in production runtime. Same runner instance for each three-executable comparison; <=10% batch median drift. First large native cases take >=1 second at calibration. Runner timeouts produce incomplete results.

**Scale/Scope**: Three startup cases and twelve processing cases (small/large across six categories), three executables, two batches per host, one initial + three warm-ups + at least ten measured fresh invocations per executable/case. Six batch jobs plus calibration, compatibility and summary jobs. Dataset sizes and time budgets are frozen before runtime changes.

## Constitution Check

*Pre-research gate*: `.specify/memory/constitution.md` is an unfilled template. Example principles are not adopted rules. No constitution violations or missing approvals are inferred. Repository guidance governs module placement, Rust conventions, checked guest-memory access, errno helpers, and fixture comparisons.

*Post-design gate*: Pass. The design preserves the execution command and runtime limits, keeps behavior in existing modules, uses locked dependencies, defines regression coverage, and adds only performance-related tooling and design artifacts. No engine replacement, unsafe guest pointer path or output buffering change is required. Benchmark failures and unstable results remain visible. No unjustified gate violations.

## Project Structure

### Documentation (this feature)

```text
specs/002-optimize-jq-performance/
  spec.md
  plan.md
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
  jq_benchmark.py     # proposed calibration, collection and summaries
  benchmark_process.py # proposed process timing and peak-memory adapters
  test_jq_benchmark.py # proposed report/statistics/failure regressions
  test_benchmark_process.py # proposed child lifecycle and metric checks
benchmarks/jq/
  draft.json          # proposed pre-freeze calibration manifest
  manifest.json       # proposed frozen workload and asset identities
  generate_inputs.py  # proposed deterministic bounded datasets
.github/workflows/
  jq-performance.yml  # proposed calibration and paired matrix
  jq-compatibility.yml
  arm64-reference.yml
  milestone-validation.yml
```

**Structure Decision**: Extend the existing single CLI repository. Keep measurement process adapters separate from statistical evaluation so lifecycle and failure semantics can be checked independently. Proposed paths are implementation deliverables, not files created by planning. Generate datasets and raw reports under `target/jq-benchmark/` to avoid repository clutter.

## Phase 0 - Research outcome

[research.md](research.md) records source-derived optimization candidates, asset acquisition, workload calibration, exact child-memory measurement, batch statistics and rejected alternatives. All planning unknowns are resolved. An empirical bottleneck ranking and viable frozen workload set remain required implementation evidence. No performance gain is claimed yet.

## Phase 1 - Design and implementation sequence

1. Add benchmark schema validation, deterministic bounded datasets and per-platform child measurement adapters. Pin asset hashes and the Rust toolchain used for comparison. Add contract regressions for invalid reports, missing cases, zero durations, metric failures and lifecycle cleanup.
2. Record the full baseline runtime revision before any runtime optimization. Build it with `--release --locked` in an isolated checkout and target directory. Preserve its complete lockfile/build identity. Calibrate all native hosts and verify baseline guest correctness and limits. Freeze one manifest across the matrix before profiling-driven optimization begins.
3. Collect diagnostic profiles separately from acceptance batches. Rank time in allocation scans, memory-region queries/string scans, bridge callbacks, guest execution and I/O. First implement the dominant source-supported candidate. Re-measure with the same manifest and retain only correctness-preserving changes. Proceed to subsequent candidates as needed to meet all gates.
4. For heap changes, represent and coalesce free spans without changing ownership on failure. For memory changes, batch metadata access within an operation and bound chunk reads by valid regions and early exits. For dispatch changes, validate slot indexes and preserve nested callbacks. For I/O changes, reduce buffer allocation while retaining existing synchronous error and flush behavior.
5. Add native fixtures and focused Rust regressions for the changed behavior. Re-run current Cargo, formatting and compatibility checks. Pin candidate identity to an immutable revision before acceptance. Acceptance builds use normal release settings and exclude diagnostics.
6. Run two full batches per host using the same binaries/manifest in each pair. Each batch job builds or retrieves all three executables and collects its complete comparison on one runner. Keep the current manual workflow policy using `workflow_dispatch` and `workflow_call`; no new automatic trigger is required by this feature. Use `fail-fast: false`, `contents: read`, immutable baseline/candidate inputs, and always upload partial reports.
7. Final summary validates every expected host/batch/case, output comparison, memory metric, stability and compatibility result before calculating acceptance. Failed and inconclusive states exit nonzero. Report native proximity separately. If 2x is not achieved, optimization remains unfinished and reports identify the remaining gaps.

## Validation design

- Heap regressions cover split/coalesce, fragmentation and reuse, zero-size allocation, exhaustion and realloc failure preservation.
- Memory fixtures cover NUL/mismatch before inaccessible pages, zero-length inputs, permissions, overflow, overlap and scan limits. Compare return values and diagnostics against existing native behavior.
- Dispatch fixtures include nested qsort callbacks, math ABI, invalid bridge slots and guest termination. I/O fixtures include short writes, stream closure, errno and ordering.
- Harness tests use controlled child programs for timing/memory/lifecycle behavior and synthetic reports for exact boundary gates. Cover 2.0 speedup, 1.10 time ratio, 1.20 memory ratio, 10% drift, duplicate/missing samples, shuffled case order, mismatched manifests, partial reports and invalid asset hashes.
- Full end-to-end scenarios and proposed commands are in [quickstart.md](quickstart.md). Interface and statistical rules are in [contracts/benchmark.md](contracts/benchmark.md).

## Risks and handling

- A native-second workload can be extremely slow under emulation. Calibration verifies guest completion within frozen budgets before runtime changes. An impossible calibration or job timeout yields failed feasibility evidence; it cannot silently remove a category or count as progress.
- Shared runner images and CPU models vary. Record identities, compare paired executions in one instance, and require stable batches. Preserve unsuccessful attempts rather than selecting favorable samples.
- Memory metrics differ by OS. Compare only identical per-host metric kinds. Never aggregate resident and committed bytes into one cross-platform memory statistic.
- A 2x improvement on every host is an acceptance target with unproven feasibility. Profiling selects work, while final paired evidence determines completion.
- Optional release tuning is evaluated independently with recorded flags and standard distributable builds. Avoid target-cpu=native settings that would make published executables host-specific.

## Complexity Tracking

No constitution violations requiring exceptions. New platform-specific process code is limited to exact timing, lifetime control and peak-memory collection required by FR-010. The implementation should use small typed helpers and existing module boundaries rather than a new runtime abstraction layer.
