# Feature Specification: Improve Windows Runtime Performance and Compatibility

**Feature Branch** `test`

**Created** 2026-12-03

**Status** Draft

**Input** Establish a Windows baseline for jq and allocation-heavy programs, improve the most expensive guest-to-host operations, expand Windows resource compatibility, evaluate ARM64 computation separately, and extend coverage to more real command-line applications.

## Clarifications

### Session 2026-12-03

- Q: Which absolute file paths should macOS CLI programs be able to open on Windows in this milestone? → A: Support Windows drive-letter absolute paths and macOS-style absolute paths mapped under a configured Windows directory.

### Session 2026-12-06

- Q: Which file operations must the new Windows compatibility workflows support? → A: Read, seek, and inspect files, write to redirected standard output and error, open files for writing, create, truncate, and append to files, create directories, rename files, and delete files.

## User Scenarios & Testing *(mandatory)*

### User Story 1 - Establish a Windows baseline (Priority: P1)

As a maintainer, I can see what the current runtime costs on Windows x86_64 so I can choose which work to prioritize and verify the result later.

**Why this priority.** A baseline makes improvements, regressions, and correctness failures visible before the runtime changes.

**Independent Test.** Run the fixed suite against the pre-change runtime on Windows and reproduce the report using its workload and environment information.

**Acceptance Scenarios**

1. **Given** pinned programs and inputs, **when** jq and the allocation-heavy programs run, **then** the report distinguishes fresh-process startup measurements from processing measurements, records whole-process peak memory, and compares standard output, standard error, and exit status against the declared references.
2. **Given** a Windows-native build of the same jq release, **when** it runs equivalent commands on the same machine, **then** the report gives the startup time difference and processing slowdown for each comparable case.
3. **Given** a missing result, wrong output, timeout, or unstable measurement, **when** the report is produced, **then** it identifies the affected case and excludes it from passing evidence.

---

### User Story 2 - Reduce the cost of frequent guest operations (Priority: P2)

As a Windows CLI user, I want commands that frequently allocate memory or access files to finish sooner while producing the same results.

**Why this priority.** Resource-heavy commands benefit when the operations responsible for the most time become cheaper.

**Independent Test.** Compare one isolated change against the current implementation on the same Windows machine and inspect performance and correctness for the target workload and the rest of the fixed suite.

**Acceptance Scenarios**

1. **Given** a ranking of the measured costs of allocation, guest memory access, file I/O, and other frequent operations, **when** a change is proposed, **then** the comparison identifies the operation it targets, includes any time and memory overhead of using host resources, and records whether the change was accepted, rejected, or deferred.
2. **Given** a workload that repeatedly allocates, resizes, and releases memory, **when** it runs before and after a change, **then** the comparison verifies its results and failure behavior and shows any difference in elapsed time and peak memory.

---

### User Story 3 - Use Windows resources with expected macOS behavior (Priority: P2)

As a Windows CLI user, I can use input files and redirected streams and let a supported macOS application create and update files and directories with the results and errors it expects.

**Why this priority.** Scripts depend on file access, stream behavior, and meaningful errors as well as correct processing.

**Independent Test.** Run file and stream cases in equivalent Windows and Apple Silicon test directories and compare the guest-visible results and resulting files and directories.

**Acceptance Scenarios**

1. **Given** three fixture files with distinct contents in the caller's working directory, at a Windows drive-letter path, and under the configured root, **when** the guest opens each file by its relative, Windows drive-letter absolute, or macOS-style absolute path, **then** it reaches the intended file and the returned bytes and counts, file position, and redirected stream output match the Apple Silicon reference for the same content.
2. **Given** a missing file, denied access, or an invalid or closed descriptor, **when** the guest requests an operation, **then** it receives the corresponding macOS error and handles it as it would on Apple Silicon.
3. **Given** equivalent writable directories and existing files, **when** the guest writes to, creates, truncates, appends to, renames, or deletes a file or creates a directory, **then** return values, resulting paths and bytes, and applicable file offsets match the Apple Silicon reference.
4. **Given** a documented workflow that requires an operation the Windows baseline handles incorrectly or leaves unsupported, **when** the case runs on the baseline and the candidate, **then** the comparison shows the original gap and the candidate matches the Apple Silicon reference.

---

### User Story 4 - Measure computation separately (Priority: P3)

As a maintainer, I can measure the cost of guest computation so I can judge whether further gains require changes to how ARM64 instructions run.

**Why this priority.** A faster file or allocation operation only reduces the part of a command's run time spent on that operation.

**Independent Test.** Run a deterministic computation-heavy workload with minimal file access and allocation after startup, then compare its results with the resource-heavy cases.

**Acceptance Scenarios**

1. **Given** the same compute-heavy workload and execution limits, **when** the current runtime and a guest execution candidate are compared, **then** both produce the expected result and the report shows the timing difference separately from resource-heavy performance.
2. **Given** the baseline and the measured effects of resource changes, **when** the maintainer reviews the remaining computation cost, **then** the report identifies at least one opportunity to reduce it, records whether to pursue it, and describes whether a faster engine warrants investigation.

---

### User Story 5 - Support another real CLI workflow (Priority: P3)

As a Windows CLI user, I can complete a documented workflow with another macOS ARM64 application after jq establishes the compatibility baseline.

**Why this priority.** Real applications expose the macOS capabilities that matter for everyday command-line use.

**Independent Test.** Run a normal command and an expected failure with the same pinned upstream application on Windows through Recarve and natively on Apple Silicon.

**Acceptance Scenarios**

1. **Given** passing Windows jq compatibility evidence, **when** the next application is selected, **then** its documented workflow identifies the macOS library and system capabilities it exercises and the gaps that need to be closed.
2. **Given** the chosen application and fixed inputs, **when** its supported command and expected failure run on Windows, **then** both match the standard output, standard error, and exit status of their Apple Silicon references under the declared comparison rules.
3. **Given** a candidate that changes shared runtime behavior, **when** existing compatibility checks run on Linux and Intel macOS, **then** every previously passing case still passes on its respective host.

### Edge Cases

- Keep the first observed invocation distinct from warmed repeats and record preparation and cache conditions. Durations below the measurement resolution cannot support a speed ratio.
- Retain missing references, timeouts, instruction-limit stops, unstable batches, unexpected exits, and output mismatches in the report. An expected nonzero exit passes only when it matches its behavioral reference.
- Cover zero-length and partial transfers, end of file, invalid descriptors, denied access, and supported filenames with spaces or non-ASCII characters. Preserve bytes through redirected streams, including line endings.
- Cover denied file or directory changes, writes through a read-only descriptor, and rename destination conflicts. Compare the reported error and resulting file contents and directory entries against the native reference.
- Renaming or deleting a final file link changes the named entry and leaves its target untouched. If either rename path uses the Windows root mapping, reject the rename without changing either entry when an endpoint cannot be verified inside the configured root.
- Check zero-size allocations, invalid guest memory ranges, and failed allocation growth against expected macOS behavior. Failed growth preserves the original allocation and its contents.

## Requirements *(mandatory)*

### Functional Requirements

- **FR-001** Before performance changes, maintainers MUST record an immutable pre-change runtime revision, calibrate representative Windows workloads, and freeze their versions, inputs, arguments, working directories, expected outcomes, output handling, and resource limits. The suite MUST include a short jq startup case, jq processing cases with stdin and file input, at least two small allocation-heavy programs covering allocation and release plus resizing, and a computation-heavy case with minimal resource access after startup.
- **FR-002** The Windows baseline MUST report fresh-process elapsed time for startup cases, elapsed time and throughput for fixed processing workloads, and peak whole-process memory for each timed case. Reports MUST define the timing boundaries, throughput units, and memory metric. Reports MUST retain raw samples, first-invocation results, medians, program and workload identities, machine and operating-system details, and reproduction steps. Build and download time MUST be outside measured intervals.
- **FR-003** Each performance candidate MUST be tested in isolation against the current implementation on the same Windows x86_64 machine with equivalent inputs, limits, environment, and output handling. Comparable jq cases MUST also include the same release running natively on that machine. The combined candidate MUST be compared with the immutable pre-change baseline before acceptance. Each comparison MUST use two independent paired batches with alternating run order and at least ten measured samples per configuration per case per batch, after at least three warm-up runs per configuration per case.
- **FR-004** Every timed case MUST be checked for expected standard output, standard error, and exit status before it can count toward acceptance. Use Apple Silicon reference results for macOS-specific behavior. Any permitted difference in host-specific path text MUST be defined for the case before measurement. Reports MUST label incomplete, failed, and unstable cases and retain their evidence.
- **FR-005** Maintainers MUST rank the measured cost of guest memory access, allocation, file I/O, and other frequently used guest-to-host operations by recording call counts and total time spent on each in diagnostic runs. Diagnostic measurement overhead MUST stay outside the acceptance timings. The investigation MUST assess host-backed guest memory, including mapping costs, and allocation alternatives. Each trial MUST account for host-call overhead where applicable and record effects on elapsed time, peak memory, and correctness before deciding whether to adopt it.
- **FR-006** For documented Windows workflows, Recarve MUST map guest file descriptors and paths to Windows resources and report equivalent macOS errors. Recarve MUST support reading, seeking, and inspecting files, writing to redirected standard output and standard error, opening files for writing, creating, truncating, and appending to files, creating directories, renaming files, and deleting files. Relative paths MUST resolve from the caller's working directory. Windows drive-letter absolute paths such as `C:/data/input.json` MUST resolve to the named Windows location. macOS-style absolute paths such as `/tmp/input.json` MUST resolve beneath a configured Windows directory, for example to `tmp/input.json` under that directory. The feature MUST document how to configure the root and how the guest receives errors when a path cannot be resolved. Covered operations MUST preserve descriptor lifetime, access permissions, byte counts, file offsets, end-of-file behavior, partial I/O, and standard-stream ordering where applicable.
- **FR-007** Windows resource support MUST close at least one gap that prevents a documented application workflow from matching macOS behavior. Shared changes MUST preserve existing guest-memory permissions, bounds, allocation ownership, instruction limits, and previously passing compatibility cases on Windows, Linux, and Intel macOS. Reports MUST identify the host and case for each compatibility result.
- **FR-008** The feature MUST report computation-heavy results separately, identify the remaining computation cost after resource improvements, and evaluate at least one opportunity to reduce that cost. Any guest execution trial MUST be measured independently of resource changes and meet the same correctness and regression checks before adoption.
- **FR-009** After jq passes Windows compatibility checks, maintainers MUST select at least one additional upstream macOS ARM64 CLI application based on the macOS libraries and system behavior needed for its intended workflow. For each application added, the feature MUST document the pinned release, supported invocation and resources, and Apple Silicon reference outcomes for at least one successful command and one expected failure.

### Key Entities *(include if feature involves data)*

- **Benchmark case** — A pinned guest program, workload category, fixed input, invocation, environment, limits, and expected outcome.
- **Runtime baseline** — The immutable pre-change runtime revision, executable identity, and results for the frozen Windows workload suite.
- **Comparison report** — Paired timing, peak-memory, and correctness observations, including native reference evidence, incomplete results, and the decision for each trial.
- **Application compatibility case** — A pinned real application and command, its required macOS capabilities, and its expected output, errors, and exit status on Apple Silicon.

## Success Criteria *(mandatory)*

### Measurable Outcomes

- **SC-001** The reproducible Windows baseline contains results for 100% of the fixed suite, with valid startup or processing timings as applicable, peak memory, and a passing correctness result for each case. The jq comparison reports the median startup time difference and processing slowdown relative to the same release running natively on Windows.
- **SC-002** The combined Windows candidate shows at least one elapsed-time improvement on a case that exercises a high-cost guest-to-host operation. Identify qualifying operations and cases from baseline diagnostics and freeze the list before timing candidates. Each adopted performance change also shows an improvement in elapsed time or peak memory on a targeted case in isolation. The improvement in each paired batch must exceed the larger of the baseline and candidate's absolute differences between batch medians for that case and metric.
- **SC-003** In both Windows comparison batches, each candidate stays within 110% of baseline median elapsed time and 120% of baseline median peak memory on every fixed case. If the higher elapsed-time median exceeds the lower one by more than 10% across batches for any compared configuration, the case is unstable and requires a new paired comparison. Incomplete or incorrect runs cannot pass.
- **SC-004** All documented Windows resource cases match their expected behavior, including separate cases for relative paths, Windows drive-letter absolute paths, and macOS-style absolute paths under the configured root, and native comparisons for file creation, writing, truncation, appending, renaming, deletion, and directory creation. The additional CLI application's successful and failing commands match their expected behavior. At least one resource case that fails with the pre-change Windows runtime passes with the candidate. Across Windows, Linux, and Intel macOS, 100% of previously passing compatibility cases remain passing. Establish the expected inventory from pinned suite and fixture definitions. Missing required results make the compatibility comparison incomplete.
- **SC-005** The final comparison contains a separate timing result for the computation-heavy case and records one decision on whether to pursue further guest execution improvements. Reaching native speed is a longer-term goal measured by the reported native comparisons.

## Assumptions

- Windows x86_64 is the primary environment for performance decisions and new resource coverage. Linux x86_64 and Intel macOS remain in scope for compatibility regression checks. The existing cross-platform jq performance feature retains its own acceptance targets.
- jq 1.8.1 is the starting release because the repository already has reference coverage for it. Windows-native jq supplies same-machine performance comparisons. Apple Silicon runs supply macOS behavior references for resource cases and additional applications.
- The benchmark uses the repository's existing sampling cadence and 10% timing and 20% memory regression tolerances as defaults. The peak-memory tolerance applies to all measured Windows cases in this feature. A fixed multiple of native speed is outside the completion criteria.
- Access to a repeatable Windows x86_64 environment, a native Apple Silicon reference, and Linux and Intel macOS compatibility environments is required to validate the feature.
- The initial expansion covers one additional real CLI workflow after jq. Broader macOS application support, a full macOS environment, and delivery of a replacement execution engine are outside this feature's scope.
