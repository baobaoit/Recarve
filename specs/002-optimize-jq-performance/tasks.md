# Tasks: Optimize jq Performance Across x86_64 Hosts

**Input**: Design documents in `specs/002-optimize-jq-performance/`.

**Prerequisites**: [plan.md](plan.md), [spec.md](spec.md), [research.md](research.md), [data-model.md](data-model.md), [command contract](contracts/benchmark.md), and [quickstart.md](quickstart.md).

**Organization**: Shared setup/foundation, then US1 (P1), US2 (P2), US3 (P2), then final verification. Task completion requires its stated result and evidence. Specification targets and the frozen manifest remain authoritative.

## Format and Paths

Each task uses an unchecked checkbox, sequential task ID, optional `[P]` and a story label in story phases. `[P]` identifies different-file work that can proceed together after its listed prerequisites. All implementation paths are repository-relative. `target/jq-benchmark/` contains generated local evidence, with durable copies in CI artifacts.

Field citations use the exact field names or semantic field labels listed under each linked entity in `data-model.md`; labels containing spaces are intentional. The data model remains the canonical source of field constraints. Schema-wide UTF-8/version/hash/path/UTC conventions apply to all implemented records.

## Phase 1: Setup (Shared Infrastructure)

**Purpose**: Establish immutable baseline and benchmark interfaces before runtime changes. Paths are repository-relative. Generated binaries, input data, profiles and reports live under `target/jq-benchmark/`.

Record baseline metadata before changing any runtime behavior. An exact Rust version, build environment and full source SHA must be available to subsequent calibration and acceptance jobs.

- [ ] T001 Create `benchmarks/jq/draft.json` with pinned guest/native asset identities from `research.md`, sample policy, initial fifteen-case inventory and the full pre-optimization runtime revision; record the exact comparison toolchain and release build settings. Keep this baseline revision fixed through the feature. Canonical fields in [data-model.md](data-model.md#workloadmanifest): `WorkloadManifest.jq_version`, `WorkloadManifest.asset records`, `WorkloadManifest.toolchain selection`, `WorkloadManifest.environment allowlist`, `WorkloadManifest.sample policy`, `WorkloadManifest.workload cases`.
  - Progress: the draft contains all 15 cases, asset hashes, the fixed baseline SHA, Rust 1.90.0, release flags and sample policy. Verify the complete toolchain/build-environment evidence and asset identities against the task before closing it.

- [x] T002 [P] Create the `calibrate`, `freeze`, `collect` and `summarize` argument parsers in `scripts/jq_benchmark.py` from [contracts/benchmark.md](contracts/benchmark.md), including explicit exit states and file paths with spaces. Leave unsupported operations as explicit errors until implemented.

- [x] T003 [P] Implement deterministic bounded JSON Lines generation in `benchmarks/jq/generate_inputs.py` for the six processing categories and three startup cases; support declared stdin/file inputs and refuse generated-byte/hash mismatches. Use manifest parameters rather than clock or process randomness. Canonical fields in [data-model.md](data-model.md#benchmarkcase): `BenchmarkCase.deterministic generator parameters`, `BenchmarkCase.input relative path`, `BenchmarkCase.input_sha256`, `BenchmarkCase.input_bytes`.

---

## Phase 2: Foundational (Blocking Prerequisites)

**Purpose**: Deliver shared collection, correctness and calibration infrastructure required by all stories.

**Gate**: Finish this phase and freeze the complete manifest before runtime optimization. These tasks implement measurement infrastructure shared by US1, US2 and US3. They do not establish an achieved speedup.

Acceptance scenarios in the spec require behavioral and performance validation. Execute those checks as part of each implementation task. Use focused regression coverage described in `plan.md` when changing measurement or runtime semantics; there is no blanket TDD requirement.

- [X] T004 Implement manifest schema validation and canonical hashing in `scripts/jq_benchmark.py`, including frozen-state transitions, exact-file hash recording, supported schema version and required category/size coverage; reject missing fields and unsupported required values. Add focused invalid-schema/hash/duplicate-case regressions to `scripts/test_jq_benchmark.py`. Canonical fields in [data-model.md](data-model.md#workloadmanifest): `WorkloadManifest.schema_version`, `WorkloadManifest.manifest_id`, `WorkloadManifest.generator_revision`, `WorkloadManifest.generator_sha256`, `WorkloadManifest.calibration evidence references`. Canonical fields in [data-model.md](data-model.md#benchmarkcase): `BenchmarkCase.case_id`, `BenchmarkCase.category`, `BenchmarkCase.size_class`, `BenchmarkCase.jq_args`, `BenchmarkCase.native_windows_args`, `BenchmarkCase.input_mode`, `BenchmarkCase.output_mode`, `BenchmarkCase.expected exit status`, `BenchmarkCase.reference_kind`, `BenchmarkCase.reference hashes if applicable`, `BenchmarkCase.instruction_limit`, `BenchmarkCase.timeout_seconds`, `BenchmarkCase.calibration duration per host`.
  - Evidence: Python tests cover missing coverage, duplicate cases and host reports, invalid hashes, and the canonical transition using synthetic three-host reports. Synthetic evidence does not qualify for T015.

- [x] T005 Implement executable verification and build-metadata ingestion in `scripts/jq_benchmark.py`; verify hashes before invocation, require host-native jq 1.8.1 and the pinned guest, and reject moving baseline revisions or batch identity changes. Canonical fields in [data-model.md](data-model.md#executableidentity): `ExecutableIdentity.role`, `ExecutableIdentity.executable_sha256`, `ExecutableIdentity.asset/revision identifier`, `ExecutableIdentity.version output`, `ExecutableIdentity.jq guest hash for Recarve roles`, `ExecutableIdentity.full source SHA`, `ExecutableIdentity.lockfile hash`, `ExecutableIdentity.Rust/C compiler versions`, `ExecutableIdentity.build profile and flags`, `ExecutableIdentity.target triple`, `ExecutableIdentity.distributable filename`.

- [x] T006 Implement host metadata capture and comparison-environment construction in `scripts/jq_benchmark.py`; assert the documented architecture, apply deterministic locale/timezone/color settings and declared Windows argument/path adaptations, and retain runner/image/CPU evidence. Canonical fields in [data-model.md](data-model.md#hostidentity): `HostIdentity.platform`, `HostIdentity.architecture`, `HostIdentity.runner_label`, `HostIdentity.runner_image_version`, `HostIdentity.CPU model`, `HostIdentity.logical CPU count`, `HostIdentity.OS version`, `HostIdentity.workflow_run_id`, `HostIdentity.job_id`, `HostIdentity.runner_instance_id`, `HostIdentity.measurement environment`.

- [x] T007 Implement the POSIX child adapter in `scripts/benchmark_process.py` using direct argv execution, file-backed I/O, monotonic nanoseconds, exact-PID wait4 ownership, process-group timeout cleanup and normalized Linux/macOS high-water marks; validate with controlled success, failure, timeout and memory-peak children in `scripts/test_benchmark_process.py`. Canonical fields in [data-model.md](data-model.md#sample): `Sample.duration_ns`, `Sample.exit_status`, `Sample.peak_memory_bytes`, `Sample.memory_metric`, `Sample.raw_memory_value`, `Sample.conversion rule`.

- [X] T008 Implement the Windows child adapter in `scripts/benchmark_process.py` with explicit ctypes signatures, correctly quoted argv, restricted I/O handle inheritance, suspended creation, Job Object assignment, resume/wait/query and deterministic cleanup. Validate assignment/query failures, paths with spaces, timeout termination and short-lived child peaks using the same Sample metric contract as the POSIX adapter; extend `scripts/test_benchmark_process.py` with Windows lifecycle regressions. This follows the POSIX adapter task because both edit the same file.
  - Evidence: all five Windows lifecycle tests passed in [job 141973932021](https://github.com/baobaoit/Recarve/actions/runs/46454580520/job/141973932021).

- [ ] T009 Implement complete fresh-process sampling in `scripts/jq_benchmark.py`: initial/warm-up/measured phases, fixed sample count, sequential three-role execution, all six ordering permutations and failure states; both Recarve roles receive identical frozen limits. Canonical fields in [data-model.md](data-model.md#sample): `Sample.sample_id`, `Sample.case_id`, `Sample.role`, `Sample.batch_id`, `Sample.phase`, `Sample.round_index`, `Sample.execution_order`, `Sample.started_at`, `Sample.execution status`, `Sample.error details`.
  - Blocker fix implemented: `collect` keeps the baseline lockfile pinned to the manifest and validates the candidate's recorded lockfile hash against `Cargo.lock` from the required full candidate commit SHA. Python tests cover distinct valid lockfile hashes and candidate revision/hash failures. T009 remains open for its sampling requirements.

- [ ] T010 Implement exact stdout/stderr/exit verification for every sample in `scripts/jq_benchmark.py`; use the host-native portable reference or declared pinned Apple Silicon reference, retain failed samples, and apply only the explicit Windows --binary adaptation. Canonical fields in [data-model.md](data-model.md#sample): `Sample.stdout/stderr artifact paths and hashes`, `Sample.correctness status`.

- [ ] T011 Implement atomic incremental `results.json` writes and strict report validation in `scripts/jq_benchmark.py`, including safe artifact paths, all expected cases before collection starts, unique sample IDs, complete rounds, immutable identities and new-attempt semantics after interruption. Canonical fields in [data-model.md](data-model.md#measurementbatch): `MeasurementBatch.schema_version`, `MeasurementBatch.report_id`, `MeasurementBatch.batch_id`, `MeasurementBatch.manifest identities`, `MeasurementBatch.host identity`, `MeasurementBatch.executable identities`, `MeasurementBatch.calibration references`, `MeasurementBatch.sample policy`, `MeasurementBatch.cases/samples`, `MeasurementBatch.setup failures`, `MeasurementBatch.compatibility evidence references`, `MeasurementBatch.collection status`.

- [ ] T012 Implement `calibrate` in `scripts/jq_benchmark.py` using the native and pre-change runtime only; capture native medians, guest correctness and completion, resource use and projected full-run budgets. Keep calibration artifacts separate from acceptance samples; failures must retain the affected case and category.

- [ ] T013 Implement `freeze` in `scripts/jq_benchmark.py` to validate calibration evidence from all three hosts, verify generator/input identities, emit `benchmarks/jq/manifest.json` and reject conflicting overwrites; follow the draft/calibrated/frozen lifecycle in [data-model.md](data-model.md#workloadmanifest).

- [X] T014 Implement calibration mode and isolated baseline builds in `.github/workflows/jq-performance.yml`: manual/reusable entry points, safe immutable refs, read-only permissions, pinned x86_64 matrix, Python/build prerequisites, verified native/guest downloads and always-upload calibration artifacts. Pin matching toolchains and record the baseline lockfile and executable metadata.
  - Evidence: [run 46454580520](https://github.com/baobaoit/Recarve/actions/runs/46454580520) built the pinned baseline and retained calibration reports and build metadata for all three hosts. Each report includes all 15 cases. The calibration outcomes are separate from this workflow wiring task.

- [ ] T015 Run the calibration workflow on all three hosts, adjust only draft parameters before optimization, generate `benchmarks/jq/manifest.json` with the freeze command and commit the frozen manifest/generator. Retain calibration reports under `target/jq-benchmark/calibration-HOST/` and durable workflow artifacts. Verify full sampling fits runner budgets; if no valid workload set fits, record the concrete feasibility gap and leave this gate incomplete.
  - Evidence: [run 46455189282](https://github.com/baobaoit/Recarve/actions/runs/46455189282) retained 15 cases per host for baseline `0daeb898a38c337f36b4de09dc3bedb427ad3c4b`. The six large native medians were 0.031–0.122 s on Linux, 0.051–0.223 s on Windows, and 0.091–0.380 s on Intel macOS. The baseline guest hit 20 million instructions on all six large cases and on `stream-small` on every host. The freeze command rejected these reports. See [the diagnostic Linux trials](quickstart.md#calibrate-and-freeze-before-optimization) for the effect of increasing the filter record count.
  - Linux boundary trial with the exact pinned baseline: a single filter input of 350,000 records (34,661,450 bytes) had a native median of 1.071 s across three runs with identical output. With a diagnostic cap of 20 billion instructions, the guest timed out at 180.002 s after writing 1,613,403 of 2,919,445 expected output bytes. Raw evidence and the replay script are under `target/jq-benchmark/diagnostic-filter-boundary/`. This local failure does not qualify as calibration evidence.
  - [Three-host filter diagnostic 46549831257](https://github.com/baobaoit/Recarve/actions/runs/46549831257) repeated that exact input with a 420 s timeout and a finite 50 billion instruction cap. Native medians were 0.861 s on Linux, 1.820 s on Windows, and 2.592 s on Intel macOS. Exact output and exit status matched on Linux (354.607 s) and Intel macOS (372.878 s). Windows timed out at 420.008 s after producing 2,317,832 of 2,919,445 stdout bytes. With baseline timing used for both Recarve roles, the filter alone projects to 9,941 s per batch on Linux and 10,477 s on Intel macOS. Linux missed the native threshold, Windows did not complete, and the diagnostic covers only one category. The workflow retains all three reports and captures. T015 remains open.
  - Linux aggregate diagnostic with the pinned baseline and draft filter used one canonical JSONL file of 600,000 records (59,499,235 bytes, SHA-256 `e52134011e4cb14608a5326c0fcb7b22e99bba906f74873ad65ef41d1e394b12`). Three fresh native runs returned the same 13-byte result with a median of 1.400 s. The guest reached a finite cap of 2 billion instructions in 48.825 s. At 50 billion instructions it reached the 180.001 s wall timeout with no output and a peak RSS of 12,058,624 bytes. An earlier driver was interrupted and the lifetime of its guest process could not be confirmed, so possible contention limits interpretation of the timeout. This filter emits only after reading the entire input, so there is no completion percentage or valid sampling projection. Reports, captures, and replay scripts are under `target/jq-benchmark/diagnostic-aggregate-600k/`.

- [ ] T016 Implement per-case median, nearest-rank p95, speedup/native slowdown and peak-memory ratio calculations plus processing geometric means and a single-batch diagnostic summary in `scripts/jq_benchmark.py`; reject invalid denominators and round only display values. Add exact-boundary, invalid-denominator and failure-retention regressions to `scripts/test_jq_benchmark.py`. Validate collector/report lifecycle with baseline-as-candidate smoke evidence in `target/jq-benchmark/smoke/`. Canonical fields in [data-model.md](data-model.md#casecomparison-and-acceptancereport): `CaseComparison.median_ns`, `CaseComparison.p95_ns`, `CaseComparison.maximum measured peak bytes`, `CaseComparison.correctness`, `CaseComparison.per-case speedup`, `CaseComparison.candidate/native slowdown`, `CaseComparison.candidate/baseline time and memory ratios`.

---

## Phase 3: User Story 1 - Process JSON Closer to Native Speed (Priority: P1)

**Goal**: Reduce elapsed time for the fixed processing workloads while preserving guest behavior and the existing invocation.

**Independent Test**: Run native jq, baseline Recarve and optimized Recarve against the frozen manifest on each host using the foundation collector. Check every output and exit status, per-case time/memory regressions and the processing speedup geometric mean. US1 can be demonstrated with the diagnostic per-batch report before the full US3 acceptance summary exists.

**Implementation policy**: The four runtime candidates below are profile-gated experiments. For a candidate with no supporting evidence, record the reason and leave production code unchanged. An experiment task is complete only after documenting its retained/rejected result and running relevant correctness checks. Passing these experiment tasks never substitutes for the US1 outcome checkpoint. Resolve CodeGraph call paths before editing runtime symbols.

- [ ] T017 [US1] Collect release baseline profiles for all processing categories and rank time in heap scans, memory validation/string reads, dispatch, guest execution and I/O. Store profiles and a candidate decision table in `target/jq-benchmark/profiles/`; add reproducible profiling commands to `specs/002-optimize-jq-performance/quickstart.md`. Keep diagnostic overhead out of acceptance builds.
  - Rolling diagnostic authorized before freeze: Linux process CPU samples from the pinned release baseline during the first 800 million guest instructions of the 600,000-record aggregate contained 930 of 2,706 samples in Unicorn's `helper_uc_tracecode` and 458 in `helper_check_exit_request_aarch64`. These are exclusive sampled instruction pointers from a 7 ms process CPU timer during an instrumented prefix. The local sampler, mappings and symbol counts are under `target/jq-benchmark/aggregate-cpu-samples/`. Full-category profiles are still outstanding.
  - [Linux CI profile](https://github.com/baobaoit/Recarve/actions/runs/46556802404) sampled 20 seconds of the pinned baseline on the same aggregate. Exclusive samples were 34.75% in `helper_uc_tracecode` and 14.62% in `helper_check_exit_request_aarch64`. A local candidate that processes the ordinary count callback directly in the trace helper passed an AArch64 loop test for exact limits and bounded callbacks. Three local pairs capped at 200 million instructions had medians of 5.628 s baseline and 4.907 s candidate. Both reached the same cap. The opt-in rolling workflow compares a complete run before considering any dependency change.
  - Two local pairs that completed a 20,000-record aggregate with the shorter callback path had medians of 14.798 s baseline and 13.518 s candidate. All four runs returned the exact total. The full-size Linux comparison is [run 46592053086](https://github.com/baobaoit/Recarve/actions/runs/46592053086).
  - Counting directly in translated ARM64 code passed the same count and callback tests. Three local pairs on the 600,000-record input capped at 200 million instructions had medians of 5.071 s baseline and 3.222 s candidate. One complete pair on the same local Linux host took 432.221 s for baseline and 267.766 s for the candidate (38.05% lower elapsed time). Both returned `179999700000` with empty stderr and exit 0. Peak RSS increased from 11,812,864 to 14,073,856 bytes (+19.14%). These are single-run diagnostic figures. Full-size CI comparison is [run 46592939194](https://github.com/baobaoit/Recarve/actions/runs/46592939194).
  - Candidate `c25435d` incorporated inline counting into normal builds. [Rolling run 46598798917](https://github.com/baobaoit/Recarve/actions/runs/46598798917) measured one complete 600,000-record aggregate per role: Linux baseline/candidate 541.603/316.207 s; Windows 600.185/343.323 s; Intel macOS 838.459/434.873 s. All outputs and exits matched. Windows peak commit increased from 76,193,792 to 80,539,648 bytes; macOS peak RSS increased from 10,133,504 to 12,713,984 bytes. These single-run diagnostics do not replace full-category profiles or acceptance batches.


- [ ] T018 [P] [US1] Evaluate the profiled heap candidate in `src/heap.rs`: implement split/coalescing free spans if supported by profiles, preserve allocation/reallocation failure ownership and arena rules, and compare the frozen workloads. Extend relevant in-module regression coverage for fragmentation, reuse, exhaustion and failed realloc; retain only a correctness-preserving measured improvement.
  - Rolling heap trial on [Linux CI](https://github.com/baobaoit/Recarve/actions/runs/46554029849) compared one complete aggregate invocation per build with identical output. Native took 1.225 s, pinned baseline 509.089 s, and the free-span candidate 508.570 s. The observed 0.10% difference in one pair did not justify retaining the change. The candidate remains available at `099e42b`. The [jq compatibility matrix](https://github.com/baobaoit/Recarve/actions/runs/46554547808) passed on all three target hosts.


- [ ] T019 [P] [US1] Evaluate the profiled memory candidate in `src/memory.rs`: batch mapping metadata within an operation and use bounded early-exit chunk scans if supported by profiles. Preserve touched-byte permissions, zero-length operations, overflow, overlap, NUL boundaries and scan limits; extend focused boundary regressions and compare frozen workloads.

- [ ] T020 [US1] Evaluate profiled dispatch overhead in `src/libsystem.rs` and `src/math.rs`: use validated slot descriptors if supported by profiles, preserving math ABI, nested guest callbacks, PC/LR redirection, termination and bridge errors. Compare frozen workloads and retain only a validated measured improvement.

- [ ] T021 [US1] Evaluate profiled I/O allocation/copy overhead in `src/libsystem.rs`: reuse bounded buffers if supported by profiles while retaining synchronous flush behavior, partial transfers, error timing, errno and descriptor/stream ordering. Compare frozen workloads and reject changes that alter observable behavior.

- [ ] T022 [US1] Add or extend descriptively named native fixtures in `.github/workflows/arm64-reference.yml` for the heap/memory/dispatch/I/O behavior actually changed, and run native Apple Silicon/reference replay plus baseline/candidate jq compatibility. Retain logs and byte/exit comparisons under `target/jq-benchmark/compatibility/`; resolve any newly failing case.

- [ ] T023 [US1] Collect frozen processing measurements on all three hosts, write per-host candidate decisions and results under `target/jq-benchmark/us1/`, and verify the spec speedup/resource/correctness goals using the diagnostic summary. If the goals remain unmet, continue profile-driven experiments in `src/heap.rs`, `src/memory.rs` and `src/libsystem.rs` within the fixed design and record remaining work; leave this outcome task incomplete until the required measured result is achieved.
  - Progress: the rolling three-host aggregate in run 46598798917 provides one diagnostic case per host. The manifest remains unfrozen; other categories, repeated samples, compatibility and acceptance gates remain outstanding.

---

## Phase 4: User Story 2 - Use jq in Repeated Short Commands (Priority: P2)

**Goal**: Measure complete fresh-process startup consistently and preserve short-command behavior as throughput changes land.

**Independent Test**: Run the frozen version, null-constant and tiny-filter cases as fresh processes, verify exact results, separate initial/warm-up/measured samples, and compare added startup milliseconds plus the per-case regression gate. The 100 ms native overhead goal is reported as aspirational.

US2 verification can run after the foundation without US1 optimizations. Final combined evidence uses the same candidate revision as the other stories.

- [ ] T024 [US2] Verify and complete startup collection in `scripts/jq_benchmark.py` and `scripts/benchmark_process.py` so each short command includes spawn, loading, processing, output and exit, with distinct initial and warmed fresh-process phases. Exercise very short durations and declared cache conditions without rounding or claiming cold filesystem caches.

- [ ] T025 [US2] Profile short invocations and evaluate supported startup changes in `src/executable.rs` and `src/libsystem.rs`; retain only evidence-supported improvements that preserve executable validation, fixups, runtime installation, stack/argument setup and instruction limits. Coordinate the shared bridge file with US1 dispatch/I/O work.

- [ ] T026 [US2] Implement the separate startup summary in `scripts/jq_benchmark.py` with native added milliseconds, initial versus warmed distributions and short-case regression results, keeping startup cases outside processing geometric means.

- [ ] T027 [US2] Run the startup acceptance scenarios on all three hosts and retain complete fresh-process outputs/measurements under `target/jq-benchmark/us2/`; resolve correctness or >10% baseline regressions and record progress toward the native startup goal.

---

## Phase 5: User Story 3 - Evaluate Performance Changes Reproducibly (Priority: P2)

**Goal**: Produce complete, repeatable cross-host evidence that cannot pass with missing, failed or unstable measurements.

**Independent Test**: Use synthetic complete and deliberately invalid batch reports to verify summary decisions, then collect two complete batches per host and verify raw artifacts, statistical gates, compatibility and reproduction metadata. Infrastructure can be validated with identical baseline/candidate binaries, which must correctly fail the 2x speedup gate. US3 does not require an achieved optimization to demonstrate correct evaluation behavior.

- [ ] T028 [US3] Implement two-batch completeness, identity and stability validation in `scripts/jq_benchmark.py`: require the same manifest/executable identities, matching host conditions, correct full inventory and no selective sample retries. Add exact-boundary, mismatched-identity, missing-sample and unstable-batch regressions in `scripts/test_jq_benchmark.py` following [data-model.md](data-model.md#validation-and-calculations).

- [ ] T029 [US3] Implement `summarize`, per-host/batch processing geometric means, native proximity, per-case time/memory gates and status precedence in `scripts/jq_benchmark.py`; emit complete `comparison.json` and `summary.md` including known failures when evidence is incomplete, and implement the documented exit codes. Canonical fields in [data-model.md](data-model.md#casecomparison-and-acceptancereport): `AcceptanceReport.acceptance status`. Preserve input report hashes, all host/batch outcomes and compatibility coverage as defined in [data-model.md](data-model.md#casecomparison-and-acceptancereport).

- [ ] T030 [US3] Implement compatibility-index validation in `scripts/jq_benchmark.py` against baseline/candidate reports and raw outputs from `scripts/jq_compat.py`; verify pinned source/guest/reference identities, every baseline-passing group/case and every benchmark reference without changing the existing compatibility report interface. Store the evidence index at `target/jq-benchmark/compatibility-index.json`.

- [ ] T031 [US3] Extend `.github/workflows/jq-performance.yml` with acceptance host/batch jobs using frozen baseline/candidate/manifest inputs, identical executable identities across each host pair, sequential three-role comparisons per runner, fixed budgets, fail-fast disabled and attempt-specific always-upload artifacts. Validate manifests and refs through structured inputs, and keep calibration separate.

- [ ] T032 [US3] Wire baseline/candidate compatibility artifact collection and final always-run evaluation into `.github/workflows/jq-performance.yml`, using the existing `.github/workflows/jq-compatibility.yml` and `.github/workflows/arm64-reference.yml` behavior; build the evidence index, fail on missing setup/host/batch/report evidence and publish explicit failed/inconclusive reasons.

- [ ] T033 [P] [US3] Document report inspection, full paired retries, immutable identifiers, per-platform peak-memory metric kinds and reproduction commands in `specs/002-optimize-jq-performance/quickstart.md`; preserve prior attempts and prohibit selecting favorable samples.

- [ ] T034 [US3] Execute two complete acceptance batches on each host through `.github/workflows/jq-performance.yml`; validate synthetic failure cases and real interrupted/unstable-report handling through `scripts/jq_benchmark.py`, retain all evidence under `target/jq-benchmark/acceptance/` plus CI artifacts, and confirm missing/invalid evidence exits nonzero.

---

## Phase 6: Polish and Cross-Cutting Validation

**Purpose**: Deliver a reviewable result with required checks and measured acceptance. Complete this phase after the chosen candidate incorporates all retained runtime changes.

- [ ] T035 Run `cargo fmt --all -- --check`, `cargo test --locked`, focused measurement/runtime regression checks and workflow lint for `.github/workflows/jq-performance.yml`; resolve failures in the changed Rust/Python/workflow files and record commands/results in `target/jq-benchmark/validation/`. Existing build prerequisites and fixture conventions remain applicable.

- [ ] T036 Execute the full guide in `specs/002-optimize-jq-performance/quickstart.md` against the immutable final candidate, resolve any command/contract drift, and verify output artifacts match `specs/002-optimize-jq-performance/contracts/benchmark.md`; rerun affected checks/evidence if code changes.

- [ ] T037 Verify the final `target/jq-benchmark/comparison/comparison.json` and CI artifacts demonstrate SC-001 through SC-005 for all hosts/batches, link exact revisions/workflow runs in `specs/002-optimize-jq-performance/quickstart.md` and summarize remaining native-speed gaps. Keep this task incomplete if any required speedup, resource, correctness or stability gate remains unmet.

## Dependencies and Execution Order

```text
Setup T001-T003
  -> Foundation T004-T016 (freeze and collector gate)
      -> US1 T017-T023 -> measured processing checkpoint
      -> US2 T024-T027 -> measured startup checkpoint
      -> US3 T028-T034 -> reproducible evaluation checkpoint
  -> Final T035-T037 after all story checkpoints and final candidate freeze
```

Within setup, T002 and T003 may run together after T001. Within the foundation, follow task order because most tasks extend `scripts/jq_benchmark.py`; T007-T008 share the process adapter and are sequential. T014 calibration workflow must exist before T015 calibration/freeze. T016 completes the shared diagnostics used by the stories.

US1 runtime changes require T015's frozen manifest and T017 profiles. T018 and T019 can run together only after profiles and with isolated measurements; run combined validation before retaining both. T020 and T021 edit the same bridge file and run sequentially. T022-T023 require the retained experiments. US2 can verify startup independently after T016; T025 must be serialized with US1 edits to `src/libsystem.rs`. US3 summary/CI work can start after T016, but final successful acceptance T034 requires the retained US1/US2 candidate and compatibility evidence. Coordinate all changes to the shared harness and workflow files. Final acceptance T037 requires passing results, not merely finished infrastructure.

### Parallel Examples per Story

- **US1**: After T017, evaluate T018 (`src/heap.rs`) and T019 (`src/memory.rs`) concurrently in separate worktrees. Measure each candidate in isolation, then validate the combination.
- **US2**: After T024, profile/evaluate T025 in runtime files while developing T026 startup summaries in `scripts/jq_benchmark.py`. Avoid overlapping US1 bridge edits and US3 harness edits.
- **US3**: After T030, T031 workflow acceptance wiring and T033 reproduction documentation can proceed in different files. T032 follows T031 in the same workflow; T034 follows summary and compatibility integration.

These examples describe possible execution scheduling, not a requirement to delegate work.

## Requirement Coverage

| Requirements | Tasks |
| --- | --- |
| FR-001, FR-002; correct guest execution and preserved compatibility | T005, T010, T017-T027, T030, T032, T035 |
| FR-003; complete deterministic frozen workload set | T001, T003-T004, T012-T015 |
| FR-004, FR-005; paired builds, conditions, fresh runs and ordering | T005-T009, T014-T016, T024, T031 |
| FR-006; raw timing/identities/distributions | T005-T011, T016, T026, T029 |
| FR-007; before/after/native summaries without omitted cases | T016, T026, T028-T029 |
| FR-008, FR-009; correctness/failure/limit handling | T004-T013, T028-T030, T034 |
| FR-010; peak-memory measurement and resource gates | T007-T008, T016, T029 |
| FR-011; reproducible commands and documentation | T002-T003, T014, T033, T036 |
| FR-012; full runner matrix, stable repeated batches | T006, T014-T015, T028, T031-T034 |
| SC-001 through SC-005; final measured feature acceptance | T023, T027, T034-T037 |

## Implementation Strategy

1. Establish a functioning collector, pinned baseline and frozen calibrated manifest first. This is the measurement prerequisite, with no runtime speed claim.
2. Deliver **US1 as the MVP** with measured processing gains and preserved behavior using diagnostic per-batch results. The foundation already covers startup inventory so runtime optimizations cannot ignore startup regressions.
3. Complete US2 startup analysis and US3 reproducible evaluation as independently verifiable increments. Their tooling may be developed alongside US1 after the shared foundation, with shared-file edits serialized.
4. Freeze the final candidate and run the full matrix. Mark final acceptance complete only with the specified speedup, correctness, memory and stability evidence on all hosts.
5. A rejected optimization is a documented experiment result. An unmet outcome remains unfinished work. Calibration infeasibility, missing hosts or unstable CI results never become a passing feature by changing workloads or thresholds.

## Notes

- The constitution is an unfilled template and adds no adopted requirements beyond repository instructions.
- Preserve existing runtime command behavior and guest limits; use checked Rust arithmetic, existing errno helpers and current guest-memory APIs.
- New focused regression coverage belongs with the behavior it protects, as described in the implementation plan. No separate test-first phase or blanket coverage target is introduced.
- Extension hooks are checked before generation and again before reporting completion. No hooks are configured for this invocation.
