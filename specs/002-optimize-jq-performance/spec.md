# Feature Specification: Optimize jq Performance Across x86_64 Hosts

**Feature Branch**: `test` (specification created on the current branch)

**Created**: 2026-11-30

**Status**: Draft

**Input**: User description: "Optimize performance of Recarve running ARM64 jq to be close to native jq on Windows, Linux, and Intel macOS x86_64."

## Clarifications

### Session 2026-11-30

- Q: Should the proposed native-speed targets be required to complete this feature? → A: Require at least 2x faster processing than current Recarve on each host, preserving correctness and regression limits. Keep native-speed targets as longer-term goals.
- Q: Which machines should provide the performance results used to accept this feature? → A: GitHub Actions runners for Windows, Linux, and Intel macOS, using paired comparisons and repeated batches. Unstable results require another measurement.

## User Scenarios & Testing *(mandatory)*

### User Story 1 - Process JSON closer to native speed (Priority: P1)

As a command-line user, I want the upstream macOS ARM64 jq executable running through Recarve to finish common JSON workloads close to native jq speed on my x86_64 host, so I can use existing jq scripts with practical turnaround times.

**Why this priority**: Reducing elapsed time is the primary user outcome, and it must preserve the results users rely on.

**Independent Test**: Run the same fixed filters and inputs with native jq and with ARM64 jq through Recarve on one host. Compare output, errors, exit status, and elapsed time using the measurement rules below. Repeat independently on all three host systems.

**Acceptance Scenarios**:

1. **Given** identical JSON input and supported filters, **When** the user runs either executable, **Then** stdout, stderr, and exit status match the declared behavioral reference and the timing report shows the native slowdown ratio.
2. **Given** filtering, aggregation, sorting, string processing, regular expressions, and streaming workloads, **When** the optimized runtime is compared with the recorded pre-change runtime, **Then** improvement and any regression are visible for each workload and each host.
3. **Given** an ordinary invocation of the ARM64 jq executable, **When** it runs through Recarve, **Then** it processes that executable and input through the existing run command without requiring the user to select performance tuning options.

---

### User Story 2 - Use jq in repeated short commands (Priority: P2)

As a script author, I want short jq invocations to start and finish quickly, so repeated commands do not accumulate excessive overhead.

**Why this priority**: Startup costs can dominate short invocations even when processing throughput improves.

**Independent Test**: Measure independent process invocations for version reporting, null input with a constant result, and a small JSON filter. Compare complete process elapsed times with native jq and the pre-change runtime.

**Acceptance Scenarios**:

1. **Given** the fixed short-command set, **When** repeated fresh processes run on a host, **Then** startup measurements include process creation, executable loading, processing, output, and exit.
2. **Given** a first invocation and subsequent invocations, **When** results are reported, **Then** the first measured invocation and warmed measurements are distinguishable and any required preparation is disclosed.

---

### User Story 3 - Evaluate performance changes reproducibly (Priority: P2)

As a maintainer, I want comparable measurements on Windows, Linux, and Intel macOS, so I can identify whether a change reduces native slowdown without hiding compatibility failures or platform regressions.

**Why this priority**: A speed claim needs repeatable evidence for every supported host.

**Independent Test**: Produce a complete report from a fixed workload manifest and inspect the raw samples, correctness results, native comparisons, and before/after comparisons for each host.

**Acceptance Scenarios**:

1. **Given** a benchmark manifest and pinned executable versions, **When** a comparison completes, **Then** every manifest case appears in the report with its identity, sample timings, correctness status, and summary metrics.
2. **Given** a timeout, incorrect result, missing executable, or unstable measurement, **When** a report is produced, **Then** the affected case is explicitly failed or inconclusive and cannot count as a performance success.
3. **Given** repeat measurements under the same conditions, **When** the workload median differs by more than 10% between measurement batches, **Then** that case is marked unstable and requires a new stable measurement before acceptance.

---

### Edge Cases

- Empty input, malformed JSON, filter compilation failures, and explicit nonzero exit statuses retain existing behavior and are checked separately from successful timing cases.
- Very small native durations require repeated fresh invocations and sufficient clock resolution; zero or rounded-to-zero durations cannot produce valid ratios.
- Large inputs and output-heavy cases include processing and output costs; output handling must be equivalent for all compared executions.
- Timeouts and instruction limits remain visible failures. Raising limits or excluding a slow case cannot be reported as an optimization.
- Locale, timezone, line endings, file paths, and platform-specific diagnostics are fixed in the manifest or compared against the native Apple Silicon behavioral reference when host-native behavior differs.
- Missing native baselines or unavailable host systems produce incomplete acceptance evidence, with no extrapolation from another host.
- Cache effects, thermal throttling, and competing workloads must be recorded or controlled before accepting measurements.

## Requirements *(mandatory)*

### Functional Requirements

- **FR-001**: Recarve MUST execute the pinned upstream macOS ARM64 jq release through its existing command-line entry point on Windows x86_64, Linux x86_64, and Intel macOS x86_64.
- **FR-002**: Performance changes MUST preserve the existing supported command arguments, stdin and file input, stdout, stderr, and exit statuses. All previously passing compatibility cases MUST remain passing.
- **FR-003**: The feature MUST provide a fixed benchmark manifest containing at least one startup case and one case each for filtering, aggregation, sorting, strings, regular expressions, and streaming. Processing cases MUST cover both a small input and a larger input that completes in at least one second in the native baseline. Inputs, filters, and case membership MUST be frozen before optimization measurements.
- **FR-004**: Each host MUST compare optimized Recarve, the recorded pre-change Recarve revision, and host-native x86_64 jq using the same jq version, equivalent inputs, arguments, environment, output handling, hardware, and operating-system session. Comparisons across different machines MUST NOT substitute for these paired measurements.
- **FR-005**: Measurements MUST use distributable optimized executables and exclude build and download time. Each case MUST include one separately reported initial sample, at least three warm-up runs, and at least ten measured runs per executable. Measured runs MUST alternate execution order to reduce ordering bias.
- **FR-006**: Reports MUST retain raw elapsed-time samples, median and 95th-percentile elapsed time, input size, input identity, filter and arguments, host details, executable identities and versions, Recarve revisions, limits, timeouts, and measurement conditions.
- **FR-007**: Reports MUST show the slowdown ratio (optimized Recarve median divided by native jq median), before/after improvement, and per-host geometric mean of processing-case slowdown ratios. Startup cases MUST have a separate summary. Failed or missing cases MUST prevent a passing aggregate result.
- **FR-008**: Correctness MUST be checked for every benchmark case before its timings qualify for acceptance. Portable cases MUST match host-native jq byte for byte and in exit status. Cases with documented platform-dependent behavior MUST match the pinned native Apple Silicon behavioral reference and disclose that distinction.
- **FR-009**: Reports MUST identify failures, timeouts, unstable samples, missing platforms, and regressions without silently removing cases or changing workloads. Resource limits MUST be identical between the pre-change and optimized runtime for each comparison.
- **FR-010**: Peak process memory MUST be measured for larger-input cases on each host using comparable measurements that include the whole Recarve process. Reports MUST show before/after memory use alongside timing results.
- **FR-011**: Maintainers MUST be able to reproduce the comparison using documented commands, pinned inputs and executables, and stated host prerequisites without editing source code.
- **FR-012**: Acceptance performance evidence MUST come from GitHub Actions x86_64 runners for Windows, Linux, and Intel macOS. Each paired comparison MUST run on the same runner instance. Two independent batches MUST meet the existing stability rule before acceptance; unstable results require a new measurement and cannot count as a pass. Reports MUST identify the runner operating-system image and processor details.

### Key Entities *(include if feature involves data)*

- **Benchmark case**: A fixed filter, arguments, input identity and size, workload category, output destination, expected behavior, timeout, and resource limits.
- **Execution baseline**: A pinned executable or Recarve revision, its version and identity, and the host on which its measurements were collected.
- **Measurement batch**: Initial sample, warm-up count, measured elapsed-time samples, peak memory observations, and recorded execution conditions for one case and executable.
- **Comparison report**: Per-case correctness, timing and memory comparisons, per-host summaries, failures, and reproduction information.

## Success Criteria *(mandatory)*

### Measurable Outcomes

- **SC-001**: On each of Windows, Linux, and Intel macOS x86_64, the geometric mean of per-case speedups across all fixed processing cases is at least 2.0 relative to the pre-change Recarve baseline. Each per-case speedup is the pre-change median elapsed time divided by the optimized median elapsed time. All fixed cases participate, with correctness and regression limits preserved.
- **SC-002**: Reports quantify progress toward the longer-term goals of at most 2.0 times host-native jq elapsed time across processing cases (geometric mean), at most 3.0 times native for any individual processing case, and at most 100 milliseconds of additional median elapsed time for each short-command case. Reaching these native-speed goals is not required to complete this feature.
- **SC-003**: Every timed case passes its correctness comparison, and 100% of previously passing compatibility cases remain passing on each host.
- **SC-004**: No fixed case has a median elapsed-time regression greater than 10% against the pre-change Recarve baseline. Peak memory for each larger-input case increases by at most 20% against that baseline.
- **SC-005**: Reports contain all fixed cases and all three host results with at least ten measured samples per executable per case. Two independent measurement batches satisfy the stability rule in User Story 3 and both meet SC-001 through SC-004.

## Assumptions

- "Native jq" means the same jq release running as an x86_64 executable directly on the same host. Native Apple Silicon execution supplies a behavioral reference for Darwin-specific cases, rather than a timing baseline across different hardware.
- jq 1.8.1 is the initial pinned release because the repository already has compatibility coverage for it. Changing the release requires regenerating all comparison baselines.
- The confirmed completion target is at least 2x faster processing than pre-change Recarve on each host, measured as the geometric mean of per-case speedups. Native-speed targets remain longer-term goals. These targets describe desired outcomes and are not measured claims.
- Optimization covers the supported jq behavior. Extending unrelated Darwin functionality and resolving existing independent compatibility gaps are outside this feature unless required to preserve existing passing cases.
- The pre-change baseline is the repository revision immediately before performance implementation begins, recorded before changes and benchmark tuning.
- GitHub Actions x86_64 runners for all three host systems, equivalent native jq builds, and an Apple Silicon behavioral reference are available during validation. Acceptance claims apply to the recorded runner environments. Benchmark input sizes must fit the currently supported runtime limits and remain fixed after baseline collection.
- The existing compatibility workflows and harness provide behavioral evidence. Performance evidence requires the controlled comparisons specified here.
