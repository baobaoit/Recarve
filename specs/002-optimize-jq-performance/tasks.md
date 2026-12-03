# Tasks: Optimize jq Performance Across x86_64 Hosts

**Input**: Design documents in `specs/002-optimize-jq-performance/`.

**Prerequisites**: [plan.md](plan.md), [spec.md](spec.md), [research.md](research.md), [data-model.md](data-model.md), [command contract](contracts/benchmark.md), and [quickstart.md](quickstart.md).

**Organization**: Shared setup/foundation, then US1 (P1), US2 (P2), US3 (P2), then final verification. Task completion requires its stated result and evidence. Specification targets and the frozen manifest remain authoritative.

## Format and Paths

Task IDs and checkmarks carry forward from earlier work. Open tasks use `[ ]`. `[P]` identifies different-file work that can proceed together after its listed prerequisites. Story tasks include their story label. Paths are repository-relative. Store generated local evidence in `target/jq-benchmark/` and retain durable copies in CI artifacts.

Field citations use the exact field names or semantic field labels listed under each linked entity in `data-model.md`; labels containing spaces are intentional. The data model remains the canonical source of field constraints. Schema-wide UTF-8/version/hash/path/UTC conventions apply to all implemented records.

## Current status

**21 of 37 tasks complete.** T001–T014, T016, T024, T026, T028–T030 and T033 cover benchmark setup, calibration and freeze tooling, collection, startup reporting, acceptance evaluation, compatibility validation and reproduction guidance. Local validation recorded 80 passing Python tests and five Windows-only skips, plus two passing Linux release tests for the vendored Unicorn counter.

**Calibration is the acceptance gate (T015).** The recorded three-host runs have yet to produce a workload set that satisfies the one-second large-case native minimum, completes correctly on the original baseline, and fits the runner budgets. The manifest remains unfrozen. Rolling measurements are diagnostic evidence.

| Remaining work | Tasks | What can happen now |
| --- | --- | --- |
| Baseline feasibility | T015 | Screen representative cases against the original baseline and native jq. Freeze after all three hosts meet the documented gates. |
| Vendored Unicorn behavior | T022 | The focused instruction-count tests passed on all three x86_64 hosts. Gather native reference replay and two-revision compatibility evidence. |
| Acceptance CI verification | T031–T032 | The workflows and final evaluator are wired. Verify artifact collection and replay on GitHub Actions with a frozen manifest. |
| Profile and measure the candidate | T017–T021, T023, T025, T027 | Use frozen workloads for processing and startup comparisons. Keep runtime changes supported by profiles and measurements. |
| Final acceptance and verification | T034–T037 | Run both batches per host, verify the final candidate and guide, and record the acceptance outcome. |

## Phase 1: Setup (Shared Infrastructure)

**Purpose**: Establish immutable baseline and benchmark interfaces before runtime changes. Paths are repository-relative. Generated binaries, input data, profiles and reports live under `target/jq-benchmark/`.

Record baseline metadata before changing any runtime behavior. An exact Rust version, build environment and full source SHA must be available to subsequent calibration and acceptance jobs.

- [x] T001 Verify the existing `benchmarks/jq/draft.json` against the asset identities in `specs/002-optimize-jq-performance/research.md` and the baseline build metadata from T014. Check the full pinned revision, its lockfile, the Rust and C toolchain evidence, release build settings, and the fifteen-case inventory. Canonical fields in [data-model.md](data-model.md#workloadmanifest): `WorkloadManifest.jq_version`, `WorkloadManifest.asset records`, `WorkloadManifest.toolchain selection`, `WorkloadManifest.environment allowlist`, `WorkloadManifest.sample policy`, `WorkloadManifest.workload cases`.
  - Evidence: downloaded the three-host artifacts from [run 46455189282](https://github.com/baobaoit/Recarve/actions/runs/46455189282). All four asset hashes match `draft.json`; all three metadata files identify baseline `0daeb898a38c337f36b4de09dc3bedb427ad3c4b`, lockfile SHA-256 `c357621ba15612a2bc371bc7e211ec89cd292a1b0babe889dc407f842a4a4c32`, Rust/Cargo 1.90.0, `cargo build --release --locked`, and per-host C compiler/target. The exact baseline commit's Cargo.lock hash matches the draft. The manifest contains 15 cases.

- [x] T002 [P] Create the `calibrate`, `freeze`, `collect` and `summarize` argument parsers in `scripts/jq_benchmark.py` from [contracts/benchmark.md](contracts/benchmark.md), including explicit exit states and file paths with spaces. Leave unsupported operations as explicit errors until implemented.

- [x] T003 [P] Implement deterministic bounded JSON Lines generation in `benchmarks/jq/generate_inputs.py` for the six processing categories and three startup cases; support declared stdin/file inputs and refuse generated-byte/hash mismatches. Use manifest parameters rather than clock or process randomness. Canonical fields in [data-model.md](data-model.md#benchmarkcase): `BenchmarkCase.deterministic generator parameters`, `BenchmarkCase.input relative path`, `BenchmarkCase.input_sha256`, `BenchmarkCase.input_bytes`.

---

## Phase 2: Foundational (Blocking Prerequisites)

**Purpose**: Deliver shared collection, correctness and calibration infrastructure required by all stories.

**Gate**: Finish this phase and freeze the complete manifest before qualifying candidate timing. Pre-freeze rolling measurements of the vendored candidate remain diagnostic. Baseline calibration uses the original pre-change runtime and host-native jq.

Acceptance scenarios in the spec require behavioral and performance validation. Execute those checks as part of each implementation task. Use focused regression coverage described in `plan.md` when changing measurement or runtime semantics; there is no blanket TDD requirement.

- [X] T004 Implement manifest schema validation and canonical hashing in `scripts/jq_benchmark.py`, including frozen-state transitions, exact-file hash recording, supported schema version and required category/size coverage; reject missing fields and unsupported required values. Add focused invalid-schema/hash/duplicate-case regressions to `scripts/test_jq_benchmark.py`. Canonical fields in [data-model.md](data-model.md#workloadmanifest): `WorkloadManifest.schema_version`, `WorkloadManifest.manifest_id`, `WorkloadManifest.generator_revision`, `WorkloadManifest.generator_sha256`, `WorkloadManifest.calibration evidence references`. Canonical fields in [data-model.md](data-model.md#benchmarkcase): `BenchmarkCase.case_id`, `BenchmarkCase.category`, `BenchmarkCase.size_class`, `BenchmarkCase.jq_args`, `BenchmarkCase.native_windows_args`, `BenchmarkCase.input_mode`, `BenchmarkCase.output_mode`, `BenchmarkCase.expected exit status`, `BenchmarkCase.reference_kind`, `BenchmarkCase.reference hashes if applicable`, `BenchmarkCase.instruction_limit`, `BenchmarkCase.timeout_seconds`, `BenchmarkCase.calibration duration per host`.
  - Evidence: Python tests cover missing coverage, duplicate cases and host reports, invalid hashes, and the canonical transition using synthetic three-host reports. Synthetic evidence does not qualify for T015.

- [x] T005 Implement executable verification and build-metadata ingestion in `scripts/jq_benchmark.py`; verify hashes before invocation, require host-native jq 1.8.1 and the pinned guest, and reject moving baseline revisions or batch identity changes. Derive and validate the resolved `unicorn-engine-sys` source against the baseline registry checksum or candidate's committed vendor tree, then carry it into Recarve executable identities. Canonical fields in [data-model.md](data-model.md#executableidentity): `ExecutableIdentity.role`, `ExecutableIdentity.executable_sha256`, `ExecutableIdentity.asset/revision identifier`, `ExecutableIdentity.version output`, `ExecutableIdentity.jq guest hash for Recarve roles`, `ExecutableIdentity.full source SHA`, `ExecutableIdentity.lockfile hash`, `ExecutableIdentity.Rust/C compiler versions`, `ExecutableIdentity.build profile and flags`, `ExecutableIdentity.target triple`, `ExecutableIdentity.distributable filename`, `ExecutableIdentity.unicorn_source`.
  - Evidence: Python tests verify registry source/checksum extraction, vendored path/tree identity, baseline identity, candidate revision/lockfile/tree validation, and role-specific identity serialization.

- [x] T006 Implement host metadata capture and comparison-environment construction in `scripts/jq_benchmark.py`; assert the documented architecture, apply deterministic locale/timezone/color settings and declared Windows argument/path adaptations, and retain runner/image/CPU evidence. Canonical fields in [data-model.md](data-model.md#hostidentity): `HostIdentity.platform`, `HostIdentity.architecture`, `HostIdentity.runner_label`, `HostIdentity.runner_image_version`, `HostIdentity.CPU model`, `HostIdentity.logical CPU count`, `HostIdentity.OS version`, `HostIdentity.workflow_run_id`, `HostIdentity.job_id`, `HostIdentity.runner_instance_id`, `HostIdentity.measurement environment`.

- [x] T007 Implement the POSIX child adapter in `scripts/benchmark_process.py` using direct argv execution, file-backed I/O, monotonic nanoseconds, exact-PID wait4 ownership, process-group timeout cleanup and normalized Linux/macOS high-water marks; validate with controlled success, failure, timeout and memory-peak children in `scripts/test_benchmark_process.py`. Canonical fields in [data-model.md](data-model.md#sample): `Sample.duration_ns`, `Sample.exit_status`, `Sample.peak_memory_bytes`, `Sample.memory_metric`, `Sample.raw_memory_value`, `Sample.conversion rule`.

- [X] T008 Implement the Windows child adapter in `scripts/benchmark_process.py` with explicit ctypes signatures, correctly quoted argv, restricted I/O handle inheritance, suspended creation, Job Object assignment, resume/wait/query and deterministic cleanup. Validate assignment/query failures, paths with spaces, timeout termination and short-lived child peaks using the same Sample metric contract as the POSIX adapter; extend `scripts/test_benchmark_process.py` with Windows lifecycle regressions. This follows the POSIX adapter task because both edit the same file.
  - Evidence: all five Windows lifecycle tests passed in [job 141973932021](https://github.com/baobaoit/Recarve/actions/runs/46454580520/job/141973932021).

- [x] T009 Implement complete fresh-process sampling in `scripts/jq_benchmark.py`: initial/warm-up/measured phases, fixed sample count, sequential three-role execution, all six ordering permutations and failure states; both Recarve roles receive identical frozen limits. Canonical fields in [data-model.md](data-model.md#sample): `Sample.sample_id`, `Sample.case_id`, `Sample.role`, `Sample.batch_id`, `Sample.phase`, `Sample.round_index`, `Sample.execution_order`, `Sample.started_at`, `Sample.execution status`, `Sample.error details`.
  - `collect` keeps the baseline lockfile pinned to the manifest and validates the candidate's recorded lockfile hash against `Cargo.lock` from its full commit SHA. Python tests cover distinct valid lockfile hashes and candidate revision/hash failures.
  - Exercise `collect` with fixtures or stubbed process execution using distinct valid role lockfiles. Check that both hashes reach `results.json`. Check that missing or short `--candidate-ref`, an invalid baseline digest, a mismatched candidate digest, and a wrong or unavailable candidate commit prevent sample launch.
  - Evidence: controlled `collect` tests verify 1/3/10 samples per role, all six measured orderings, identical frozen timeout/instruction limits, distinct valid baseline/candidate lockfile hashes, and retained failed rows.

- [x] T010 Implement exact stdout/stderr/exit verification for every sample in `scripts/jq_benchmark.py`; use the host-native portable reference or declared pinned Apple Silicon reference, retain failed samples, and apply only the explicit Windows --binary adaptation. Canonical fields in [data-model.md](data-model.md#sample): `Sample.stdout/stderr artifact paths and hashes`, `Sample.correctness status`.
  - Check the existing comparison through `collect`. Verify that a portable reference comes from the verified host-native result and that the pinned Apple Silicon result is used only for declared cases. Exercise byte mismatches in each stream, exit mismatches, and the declared Windows argument handling. Verify that failed samples retain their output and exit status. See [data-model.md](data-model.md#sample) for `Sample.exit_status`.
  - Evidence: controlled collector tests exercise stdout, stderr and exit mismatches, verify captured artifact hashes/paths and preserve exit values; the Windows `--binary` argument regression passes.

- [x] T011 Implement atomic incremental `results.json` writes and strict report validation in `scripts/jq_benchmark.py`, including safe artifact paths, all expected cases before collection starts, unique sample IDs, complete rounds, immutable identities and new-attempt semantics after interruption. Canonical fields in [data-model.md](data-model.md#measurementbatch): `MeasurementBatch.schema_version`, `MeasurementBatch.report_id`, `MeasurementBatch.batch_id`, `MeasurementBatch.manifest identities`, `MeasurementBatch.host identity`, `MeasurementBatch.executable identities`, `MeasurementBatch.calibration references`, `MeasurementBatch.sample policy`, `MeasurementBatch.cases/samples`, `MeasurementBatch.setup failures`, `MeasurementBatch.compatibility evidence references`, `MeasurementBatch.collection status`.
  - Verify the initial inventory and incremental writes by interrupting a controlled collection. Require a new report directory for retry. Add single-report checks for missing or duplicate rounds, unknown cases, and artifact paths outside the report. Reuse this reader in T028 to compare complete batches.
  - Evidence: `validate_measurement_batch` checks report identities, unique samples, phase/round/order coverage, safe artifact paths and exact artifact hashes; an interrupted collector test reads the atomic partial report and verifies retry rejection in the same directory.

- [x] T012 Implement `calibrate` in `scripts/jq_benchmark.py` using the native and pre-change runtime only; capture native medians, guest correctness and completion, resource use and projected full-run budgets. Keep calibration artifacts separate from acceptance samples; failures must retain the affected case and category.
  - Verify the existing implementation against the contract. Check that failures retain timing and partial captures, and that the complete projection uses the declared sample counts and original baseline timing for both emulated roles. Account for build, setup, artifact and compatibility overhead in the run plan for T015.
  - Evidence: controlled calibration tests verify the 3-run native median, exact two-batch projection using baseline time for both Recarve roles, and retained baseline mismatch timing/output/category.

- [x] T013 Implement `freeze` in `scripts/jq_benchmark.py` to validate calibration evidence from all three hosts, verify generator/input identities, emit `benchmarks/jq/manifest.json` and reject conflicting overwrites; follow the draft/calibrated/frozen lifecycle in [data-model.md](data-model.md#workloadmanifest).
  - Verify the existing reader rejects missing or repeated hosts, stale draft/input or generator identities, invalid durations or memory metrics and qualification failures. Recompute the projected sampling time from raw durations for the T015 budget check. Use synthetic records for focused reader checks and real artifacts for the freeze decision.
  - Evidence: synthetic three-host freeze tests cover canonical output, duplicate/missing hosts/cases, failed runs, invalid memory metrics and stale generator identity; real reports remain rejected by the documented T015 qualification gates.

- [X] T014 Implement calibration mode and isolated baseline builds in `.github/workflows/jq-performance.yml`: manual/reusable entry points, safe immutable refs, read-only permissions, pinned x86_64 matrix, Python/build prerequisites, verified native/guest downloads and always-upload calibration artifacts. Pin matching toolchains and record the baseline lockfile and executable metadata.
  - Evidence: [run 46454580520](https://github.com/baobaoit/Recarve/actions/runs/46454580520) built the pinned baseline and retained calibration reports and build metadata for all three hosts. Each report includes all 15 cases. The calibration outcomes are separate from this workflow wiring task.

- [ ] T015 Run the calibration workflow on all three hosts, finalize draft parameters before qualifying candidate measurements, generate `benchmarks/jq/manifest.json` with the freeze command and commit the frozen manifest/generator. Retain calibration reports under `target/jq-benchmark/calibration-HOST/` and durable workflow artifacts. Verify full sampling fits runner budgets. If no valid workload set fits, record the concrete feasibility gap and leave this gate incomplete.
  - Reuse recorded failures to choose which draft cases to screen first. Try deterministic representative sizes or equivalent supported filters that keep each required category and size class. Select parameters using original-baseline and native measurements only.
  - For each candidate draft on each host, check the native median floor, baseline correctness and completion, finite limits and large-case peak metric. For the complete set, project per-batch and full-attempt time and compare it with configured runner budgets, including the overhead of jobs that perform builds, setup, artifact handling or compatibility work.
  - Rerun the complete three-host calibration on the final draft and freeze only when the recorded gates pass. Otherwise retain the failing host and case IDs, limits, durations, and budget gap for a decision on feasibility.
  - Evidence: [run 46455189282](https://github.com/baobaoit/Recarve/actions/runs/46455189282) retained 15 cases per host for baseline `0daeb898a38c337f36b4de09dc3bedb427ad3c4b`. The six large native medians were 0.031–0.122 s on Linux, 0.051–0.223 s on Windows, and 0.091–0.380 s on Intel macOS. The baseline guest hit 20 million instructions on all six large cases and on `stream-small` on every host. The freeze command rejected these reports. See [the diagnostic Linux trials](quickstart.md#calibrate-and-freeze-for-acceptance) for the effect of increasing the filter record count.
  - Linux boundary trial with the exact pinned baseline: a single filter input of 350,000 records (34,661,450 bytes) had a native median of 1.071 s across three runs with identical output. With a diagnostic cap of 20 billion instructions, the guest timed out at 180.002 s after writing 1,613,403 of 2,919,445 expected output bytes. Raw evidence and the replay script are under `target/jq-benchmark/diagnostic-filter-boundary/`. This local failure does not qualify as calibration evidence.
  - [Three-host filter diagnostic 46549831257](https://github.com/baobaoit/Recarve/actions/runs/46549831257) repeated that exact input with a 420 s timeout and a finite 50 billion instruction cap. Native medians were 0.861 s on Linux, 1.820 s on Windows, and 2.592 s on Intel macOS. Exact output and exit status matched on Linux (354.607 s) and Intel macOS (372.878 s). Windows timed out at 420.008 s after producing 2,317,832 of 2,919,445 stdout bytes. With baseline timing used for both Recarve roles, the filter alone projects to 9,941 s per batch on Linux and 10,477 s on Intel macOS. Linux missed the native threshold, Windows did not complete, and the diagnostic covers only one category. The workflow retains all three reports and captures. T015 remains open.
  - Linux aggregate diagnostic with the pinned baseline and draft filter used one canonical JSONL file of 600,000 records (59,499,235 bytes, SHA-256 `e52134011e4cb14608a5326c0fcb7b22e99bba906f74873ad65ef41d1e394b12`). Three fresh native runs returned the same 13-byte result with a median of 1.400 s. The guest reached a finite cap of 2 billion instructions in 48.825 s. At 50 billion instructions it reached the 180.001 s wall timeout with no output and a peak RSS of 12,058,624 bytes. An earlier driver was interrupted and the lifetime of its guest process could not be confirmed, so possible contention limits interpretation of the timeout. This filter emits only after reading the entire input, so there is no completion percentage or valid sampling projection. Reports, captures, and replay scripts are under `target/jq-benchmark/diagnostic-aggregate-600k/`.
  - The same 600,000-record aggregate completed on the original baseline in [rolling run 46598798917](https://github.com/baobaoit/Recarve/actions/runs/46598798917). Substituting the baseline for both emulated roles and using 14 invocations per role projects 4.22 h on Linux, 4.68 h on Windows and 6.54 h on Intel macOS for a single batch of this case alone. This estimate uses one invocation per role, excludes the other 14 cases and CI overhead, and cannot qualify the draft for freeze.
  - Local Linux native-only screening with pinned jq 1.8.1 found 350,000 records above the 1 s floor for both aggregate (1.106 s median) and filter (1.373 s median). All 21 samples across the tested sizes matched exact expected output and exit status. Raw evidence is under `target/jq-benchmark/native-aggregate-screen/` and `target/jq-benchmark/native-filter-screen/`. The same filter at 350,000 records was below 1 s on the earlier Linux CI runner. Check the floor on CI before scheduling baseline probes.
  - [Native CI screen 47075914922](https://github.com/baobaoit/Recarve/actions/runs/47075914922) replayed the exact 350k fixtures with three fresh native processes per case and host. Aggregate/filter medians were 1.042/1.265 s on Linux, 1.525/1.893 s on Windows and 3.949/4.214 s on Intel macOS; all captures matched. An [earlier attempt](https://github.com/baobaoit/Recarve/actions/runs/47075408062) measured 0.708/0.860 s on Linux, so 350k is near the runner-dependent threshold. Probe baseline completion and confirm the floor on the intended runner before selecting either case.
  - Next aggregate probe: use 425,000 records (42,112,875 bytes, SHA-256 `6a82fe5f865666a83613ca86bf0d47f09011f85b6c889f1233c33ff6f32ba611`). The Linux local native median was 1.422 s across three correct runs. Verify the native floor and pinned baseline completion on the same CI runner, including exact output, exit and peak memory. The 360-minute limit applies to the whole batch; budget 14 native and 28 baseline-equivalent invocations per case plus overhead.

- [x] T016 Complete the single-batch diagnostic calculations in `scripts/jq_benchmark_stats.py` and their integration in `scripts/jq_benchmark.py`. Use `scripts/test_jq_benchmark_stats.py` for exact-boundary, invalid-denominator and failure-retention cases. Canonical fields in [data-model.md](data-model.md#casecomparison-and-acceptancereport): `CaseComparison.median_ns`, `CaseComparison.p95_ns`, `CaseComparison.maximum measured peak bytes`, `CaseComparison.correctness`, `CaseComparison.per-case speedup`, `CaseComparison.candidate/native slowdown`, `CaseComparison.candidate/baseline time and memory ratios`.
  - Check that collection writes `results.json` and `diagnostic.json` for a complete run, and preserves the failed case and reports incomplete coverage for an interrupted run. Use a synthetic frozen fixture and controlled samples before T015 has a real manifest. Retain smoke evidence under `target/jq-benchmark/smoke/`. Cover identical timing data in the synthetic comparison while retaining valid distinct role metadata.
  - Evidence: 11 diagnostic tests cover medians, nearest-rank p95, exact ratios, invalid denominators, resource metric mismatches, known correctness failures, timeout/incomplete status, duplicates, artifact traversal/hash validation, equal role timing with distinct executable identities and processing geometric means.

**Checkpoint**: The collector and diagnostic reader can be exercised with fixtures. T015 requires real, qualifying calibration on all three hosts before adopting the frozen manifest.

---

## Phase 3: User Story 1 - Process JSON Closer to Native Speed (Priority: P1)

**Goal**: Reduce elapsed time for the fixed processing workloads while preserving guest behavior and the existing invocation.

**Independent Test**: Run native jq, baseline Recarve and optimized Recarve against the frozen manifest on each host using the foundation collector. Check every output and exit status, per-case time/memory regressions and the processing speedup geometric mean. US1 can be demonstrated with the diagnostic per-batch report before the full US3 acceptance summary exists.

**Implementation policy**: The four runtime candidates below are profile-gated experiments. For a candidate with no supporting evidence, record the reason and leave production code unchanged. An experiment task is complete only after documenting its retained/rejected result and running relevant correctness checks. Passing these experiment tasks never substitutes for the US1 outcome checkpoint. Resolve CodeGraph call paths before editing runtime symbols.

- [ ] T017 [US1] Collect release baseline profiles for all processing categories and rank time in heap scans, memory validation/string reads, dispatch, guest execution and I/O. Store profiles and a candidate decision table in `target/jq-benchmark/profiles/`; add reproducible profiling commands to `specs/002-optimize-jq-performance/quickstart.md`. Keep diagnostic overhead out of acceptance builds.
  - After freeze, profile the baseline and the vendored build across all six processing categories. Compare time in the Unicorn counter and remaining guest execution with the existing bridge and I/O costs. Use the result to decide which of T018–T021 merit an experiment.
  - Recheck large-case peak RSS on Intel macOS. Record metric kind and maximum peak per role, and investigate any reproducible increase before retaining the measured candidate.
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
  - Port the cases in `benchmarks/jq/experiments/check-unicorn-count.c` to `tests/unicorn_instruction_count.rs` through the normal Rust dependency. Cover limits 1–16, expected PC and register values, bounded hook hits and removal, repeated starts, transitions to and from unlimited mode, and immediate stop before instruction execution.
  - Run the focused test with `cargo test --release --locked --test unicorn_instruction_count` on Linux, Windows and Intel macOS for the vendored path. Retain host and executable build identities with results. Run the tests outside timed samples.
  - Progress: [run 47074048314](https://github.com/baobaoit/Recarve/actions/runs/47074048314) passed the vendored Unicorn release probe on Linux, Windows and Intel macOS at `cbffabc` and uploaded test logs and provenance. The preceding Windows run failed while decoding Cargo metadata before tests started. The two-revision compatibility and native reference replay are pending.
  - The `compatibility-replay` workflow mode accepts distinct full baseline and candidate commit SHAs and starts both jq compatibility comparisons and both ARM64 reference replays independently of manifest freeze. Review the compatibility reports for regressions against the baseline. Replay evidence is pending.
  - Reuse existing native nested `qsort` and `atexit` fixtures for bridge redirection, return and termination. Run the native reference replay and jq compatibility for the original baseline and candidate, and compare outputs and statuses before closing this task. Add fixtures for behavior missing coverage if later runtime changes touch it.

- [ ] T023 [US1] Collect frozen processing measurements on all three hosts, write per-host candidate decisions and results under `target/jq-benchmark/us1/`, and verify the spec speedup/resource/correctness goals using the diagnostic summary. If the goals remain unmet, continue profile-driven experiments in `src/heap.rs`, `src/memory.rs` and `src/libsystem.rs` within the fixed design and record remaining work; leave this outcome task incomplete until the required measured result is achieved.
  - Progress: the rolling three-host aggregate in run 46598798917 provides one diagnostic case per host. The manifest remains unfrozen; other categories, repeated samples, compatibility and acceptance gates remain outstanding.

---

## Phase 4: User Story 2 - Use jq in Repeated Short Commands (Priority: P2)

**Goal**: Measure complete fresh-process startup consistently and preserve short-command behavior as throughput changes land.

**Independent Test**: Run the frozen version, null-constant and tiny-filter cases as fresh processes, verify exact results, separate initial/warm-up/measured samples, and compare added startup milliseconds plus the per-case regression gate. The 100 ms native overhead goal is reported as aspirational.

US2 verification can run after the foundation without US1 optimizations. Final combined evidence uses the same candidate revision as the other stories.

- [x] T024 [US2] Verify and complete startup collection in `scripts/jq_benchmark.py` and `scripts/benchmark_process.py` so each short command includes spawn, loading, processing, output and exit, with distinct initial and warmed fresh-process phases. Exercise very short durations and declared cache conditions without rounding or claiming cold filesystem caches.
  - Evidence: the controlled startup collector regression checks sub-millisecond integer nanoseconds for all three sample phases and roles. Reports declare fresh processes with uncontrolled shared filesystem caches and no flush. Existing process-adapter tests cover actual process execution and timing.
  - Use controlled startup samples to check [data-model.md](data-model.md#sample) fields `Sample.phase` and `Sample.duration_ns`. Verify that a short positive duration survives serialization and that reports retain initial and warm-up observations separately from measured samples.

- [ ] T025 [US2] Profile short invocations and evaluate supported startup changes in `src/executable.rs` and `src/libsystem.rs`; retain only evidence-supported improvements that preserve executable validation, fixups, runtime installation, stack/argument setup and instruction limits. Coordinate the shared bridge file with US1 dispatch/I/O work.

- [x] T026 [US2] Implement the separate startup summary in `scripts/jq_benchmark.py` with native added milliseconds, initial versus warmed distributions and short-case regression results, keeping startup cases outside processing geometric means.
  - Evidence: a CLI regression reads a synthetic Linux A/B pair and checks the three startup phases, native added milliseconds, and the separate processing geometric mean in `comparison.json`.

- [ ] T027 [US2] Run the startup acceptance scenarios on all three hosts and retain complete fresh-process outputs/measurements under `target/jq-benchmark/us2/`; resolve correctness or >10% baseline regressions and record progress toward the native startup goal.

---

## Phase 5: User Story 3 - Evaluate Performance Changes Reproducibly (Priority: P2)

**Goal**: Produce complete, repeatable cross-host evidence that cannot pass with missing, failed or unstable measurements.

**Independent Test**: Use complete synthetic reports with valid registry baseline and vendor candidate identities. Equal synthetic timing data must fail the speedup gate. Missing, mismatched or unstable reports must produce a nonzero result. Then collect two real batches per host and verify artifact identities, statistical gates, compatibility and reproduction metadata.

- [x] T028 [US3] Implement two-batch completeness, identity and stability validation in `scripts/jq_benchmark.py`: require the same manifest/executable identities, matching host conditions, correct full inventory and no selective sample retries. Add exact-boundary, mismatched-identity, missing-sample and unstable-batch regressions in `scripts/test_jq_benchmark.py` following [data-model.md](data-model.md#validation-and-calculations).
  - Evidence: the evaluator requires A/B reports for all three hosts and verifies the exact manifest digest, common candidate revision, and matching paired identities. Tests cover the inclusive 10% bound, identity mismatch, missing samples and unstable timings. A partial pair cannot supply stability calculations.
  - Include `unicorn_source` and the per-role lockfile digest when comparing identities across A and B. Cover the expected registry baseline plus vendored candidate, a different vendor tree or executable across batches, and missing provenance in new acceptance evidence.
  - Use the T011 reader before pairing. Require exactly one A and one B for each target platform, then compare those batches against the canonical [data-model.md](data-model.md#measurementbatch) fields `MeasurementBatch.batch_id`, `MeasurementBatch.manifest identities`, `MeasurementBatch.host identity` and `MeasurementBatch.executable identities`. Apply the drift calculation only to comparable measurements.

- [x] T029 [US3] Implement `summarize`, per-host/batch processing geometric means, native proximity, per-case time/memory gates and status precedence in `scripts/jq_benchmark.py`; emit complete `comparison.json` and `summary.md` including known failures when evidence is incomplete, and implement the documented exit codes. Canonical fields in [data-model.md](data-model.md#casecomparison-and-acceptancereport): `AcceptanceReport.acceptance status`. Preserve input report hashes, all host/batch outcomes and compatibility coverage as defined in [data-model.md](data-model.md#casecomparison-and-acceptancereport).
  - Evidence: tests exercise an equal-timing matrix, inclusive per-case bounds, incomplete inputs, known failure precedence, and CLI evaluation of a serialized synthetic host pair.
  - Reuse the T016 calculations and T026 startup summary. Evaluate unrounded per-case gates before calculating the host aggregates. Keep each fixed case visible with its failure or missing-evidence reason.
  - Write both reports and map the outcome to the [documented exit code](contracts/benchmark.md#exit-codes). Exercise a passing synthetic matrix, an equal-timing matrix, and a known failing case with incomplete evidence.

- [x] T030 [US3] Implement compatibility-index validation in `scripts/jq_benchmark.py` against baseline/candidate reports and raw outputs from `scripts/jq_compat.py`; verify pinned source/guest/reference identities, every baseline-passing group/case and every benchmark reference without changing the existing compatibility report interface. Store the evidence index at `target/jq-benchmark/compatibility-index.json`.
  - Evidence: the reader checks three target pairs against the same pinned native report, its raw streams and per-case exits, the runtime report sidecars, and the frozen benchmark references. Tests cover missing artifacts/hosts, mismatches, existing baseline gaps, and a candidate regression.
  - Connect the verified result to `summarize`. Exercise one baseline-passing case that fails on the candidate and one missing or mismatched reference artifact. Confirm the report explains the difference between a known regression and incomplete evidence. See [data-model.md](data-model.md#casecomparison-and-acceptancereport) for `AcceptanceReport.acceptance status`.

- [ ] T031 [US3] Extend `.github/workflows/jq-performance.yml` with acceptance host/batch jobs using frozen baseline/candidate/manifest inputs, identical executable identities across each host pair, sequential three-role comparisons per runner, fixed budgets, fail-fast disabled and attempt-specific always-upload artifacts. Validate manifests and refs through structured inputs, and keep calibration separate.
  - Progress: the reusable acceptance workflow builds each role once per host and transfers verified binaries to six collection jobs. Workflow lint passes. Validate artifact reuse and job outcomes on Actions once T015 yields a frozen manifest.
  - Accept immutable baseline and candidate SHAs and verify the baseline against the manifest. Check out each runtime separately, ensure the candidate commit is available in the tooling repository, and pass its exact SHA to `collect --candidate-ref`.
  - On each host run `cargo metadata --locked --format-version 1` under the build's configuration. Inspect `unicorn-engine-sys` resolution. Read the registry checksum from the original lockfile and resolve the candidate vendor tree from the recorded commit and Cargo manifest path. Build both roles once with their own committed lockfiles and check the resulting executable hashes.
  - Have the workflow write the [data-model.md](data-model.md#buildmetadata) fields `BuildMetadata.source_sha`, `BuildMetadata.binary_sha256`, `BuildMetadata.lockfile_sha256`, `BuildMetadata.rustc_version`, `BuildMetadata.c_compiler_version`, `BuildMetadata.target_triple`, `BuildMetadata.host`, `BuildMetadata.build_command`, and `BuildMetadata.unicorn_source` to `metadata.json` beside each executable.
  - In `scripts/jq_benchmark.py`, check the metadata before sampling and populate the result from the [data-model.md](data-model.md#executableidentity) fields `ExecutableIdentity.unicorn_source`, `ExecutableIdentity.unicorn_source.kind`, `ExecutableIdentity.unicorn_source.version`, `ExecutableIdentity.unicorn_source.registry_checksum`, `ExecutableIdentity.unicorn_source.vendor_path`, and `ExecutableIdentity.unicorn_source.vendor_tree_oid`. Check each field against its role and committed source. Keep calibration and historical diagnostic reader behavior consistent with the contract.
  - Pass identical verified executable bytes and metadata to the A and B jobs for that host. Prepare inputs and verified jq assets before timing, assert host conditions and upload artifacts with both revision identities, host, batch and attempt.

- [ ] T032 [US3] Wire baseline/candidate compatibility artifact collection and final always-run evaluation into `.github/workflows/jq-performance.yml`, using the existing `.github/workflows/jq-compatibility.yml` and `.github/workflows/arm64-reference.yml` behavior; build the evidence index, fail on missing setup/host/batch/report evidence and publish explicit failed/inconclusive reasons.
  - Progress: the performance workflow invokes revision-specific compatibility and ARM64 replays and runs the final evaluator even on job failures. Workflow lint passes. End-to-end artifact wiring remains to be verified on Actions.
  - Add explicit runtime checkout inputs to both reusable workflows. Pass the baseline and candidate SHAs independently. Publish revision- and attempt-specific artifacts, or share one pinned Apple Silicon reference for both runtime replays. Verify the intended revision and reference identities in the evidence index before evaluating compatibility.

- [x] T033 [P] [US3] Document report inspection, full paired retries, immutable identifiers, per-platform peak-memory metric kinds and reproduction commands in `specs/002-optimize-jq-performance/quickstart.md`; preserve prior attempts and prohibit selecting favorable samples.
  - Evidence: the quickstart documents the acceptance inputs, report and artifact locations, attempt isolation, and per-platform peak metrics.

- [ ] T034 [US3] Execute two complete acceptance batches on each host through `.github/workflows/jq-performance.yml`; validate synthetic failure cases and real interrupted/unstable-report handling through `scripts/jq_benchmark.py`, retain all evidence under `target/jq-benchmark/acceptance/` plus CI artifacts, and confirm missing/invalid evidence exits nonzero.
  - Verify the workflow inputs, executable artifact hashes and compatibility revisions before dispatch. Retain both complete batches per host and the final summary. When a host pair is unstable, retain the failed attempt and rerun both batches for that host.

---

## Phase 6: Polish and Cross-Cutting Validation

**Purpose**: Deliver a reviewable result with required checks and measured acceptance. Complete this phase after the chosen candidate incorporates all retained runtime changes.

- [ ] T035 Run `cargo fmt --all -- --check`, `cargo test --locked`, focused measurement/runtime regression checks and workflow lint for `.github/workflows/jq-performance.yml`; resolve failures in the changed Rust/Python/workflow files and record commands/results in `target/jq-benchmark/validation/`. Existing build prerequisites and fixture conventions remain applicable.

- [ ] T036 Execute the full guide in `specs/002-optimize-jq-performance/quickstart.md` against the immutable final candidate, resolve any command/contract drift, and verify output artifacts match `specs/002-optimize-jq-performance/contracts/benchmark.md`; rerun affected checks/evidence if code changes.

- [ ] T037 Verify the final `target/jq-benchmark/comparison/comparison.json` and CI artifacts demonstrate SC-001 through SC-005 for all hosts/batches, link exact revisions/workflow runs in `specs/002-optimize-jq-performance/quickstart.md` and summarize remaining native-speed gaps. Keep this task incomplete if any required speedup, resource, correctness or stability gate remains unmet.

## Dependencies and Execution Order

```text
Baseline audit and calibration (T001, T012–T014) -> freeze (T015)
Collector checks (T009–T011) -> diagnostics (T016) -> startup collection/summary (T024, T026)
Single-report validation (T011) -> paired validation (T028) -> summarize and compatibility (T029, T030)
Build identity and batch CI (T031) -> compatibility CI and final evaluation (T032)
Frozen workload + diagnostics -> US1 processing evidence (T017–T023)
Frozen workload + startup collection/summary -> US2 startup evidence (T025, T027)
US1 and US2 evidence + acceptance tooling + compatibility -> US3 final batches (T034)
Final checks and reproduction (T035, T036) + passing batches (T034) -> acceptance record (T037)
```

Start the focused T022 counter checks alongside T015. Rerun relevant T022 checks after runtime changes and use T032 for the same-run compatibility evidence in T034. Use synthetic reports and build fixtures for T016, T024, T026 and T028–T033 while the real manifest is pending. T029 can exercise the statistical output with synthetic compatibility results while T030 is being defined. Integrate T030 before a summary can pass. Serialize changes to the shared collector and workflow files. Start T034's real batches once the manifest, candidate revision, acceptance workflow and compatibility jobs are ready.

### Parallel Examples per Story

- **US1**: Run T022's focused regression while baseline calibration is underway. After T017, evaluate T018 in `src/heap.rs` and T019 in `src/memory.rs` in separate checkouts if the profiles justify both. Measure each in isolation, then validate any combined candidate.
- **US2**: Once T024 verifies startup collection, T026 can use synthetic results while T025 profiles frozen workloads. Serialize T025 with any US1 edits in `src/libsystem.rs`.
- **US3**: T033 can draft reproduction steps while T031 works on acceptance CI. Once the metadata contract is implemented, T031's workflow work can proceed alongside report fixture work in T028–T030. T032 follows T031 where both edit `jq-performance.yml`.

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

1. Establish baseline calibration feasibility and validate the vendored counter's correctness on ordinary locked builds.
2. Deliver the US1 MVP with a frozen manifest, a validated vendored build, and correct processing measurements and per-host diagnostics. Use startup results to catch regressions while choosing the candidate.
3. Complete the separate US2 startup report and US3 report and CI validation. Use synthetic evidence for the readers and CI preflight while calibration is underway.
4. Pin the final candidate, run all host and batch checks, and record the speedup, correctness, memory and stability outcomes. Preserve failed calibration and acceptance evidence for any unmet gate.

## Notes

- The constitution is an unfilled template and adds no adopted requirements beyond repository instructions.
- Preserve existing runtime command behavior and guest limits; use checked Rust arithmetic, existing errno helpers and current guest-memory APIs.
- New focused regression coverage belongs with the behavior it protects, as described in the implementation plan. No separate test-first phase or blanket coverage target is introduced.
- Extension hooks are checked before generation and again before reporting completion. No hooks are configured for this invocation.
