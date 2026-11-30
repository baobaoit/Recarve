# Feature Specification: Run macOS ARM64 CLI Tools

**Feature Branch**: `recarve/arm64-probe`

**Created**: 2026-11-28

**Status**: Draft

**Input**: Define Recarve's first milestone for running macOS Apple Silicon command-line tools on x86_64 Windows, Linux, and Intel macOS. Use the original Apple Silicon build of jq as the first compatibility target. Use the native reference and compatibility workflows to verify behavior.

## User Scenarios & Testing *(mandatory)*

### User Story 1 - Run the Apple Silicon release of jq (Priority: P1)

As a developer or script author on Windows, Linux, or Intel macOS, I can run the upstream macOS ARM64 build of jq on my host. I can pass filters and options, pipe in JSON, read input files, and use the command's output and exit status in scripts.

**Why this priority**: Running an existing Apple Silicon command-line binary on each target host is the first proof of the runtime's value.

**Independent Test**: Run the upstream jq 1.8.1 Apple Silicon executable through Recarve on each target host with the arguments and sample inputs used on Apple Silicon. Compare the observed command behavior.

**Acceptance Scenarios**:

1. **Given** the upstream macOS ARM64 release executable and an x86_64 target host, **When** the user runs the version command and pipes `[6,12,24]` into the `add` filter, **Then** the version matches the native run and the filter writes `42` followed by a newline to standard output, writes nothing to standard error, and exits with status 0.
2. **Given** the same working directory layout and fixture files on each host, **When** the user supplies a relative path to a JSON input file or a jq filter file, **Then** the file is read relative to the caller's working directory and the result matches native jq.
3. **Given** a filter using raw, streaming, or null-input mode, **When** it runs with the same arguments and input bytes as the native run, **Then** its output, errors, and exit status match the corresponding native result.
4. **Given** an undefined filter or a command that explicitly exits with status 7, **When** the user runs each command, **Then** its messages appear on the same streams as on Apple Silicon and the exit statuses are 3 and 7, respectively.

---

### User Story 2 - Identify execution failures (Priority: P2)

As a CLI user, I can tell whether my command failed inside the tool or Recarve could not run the executable, so I know what to fix.

**Why this priority**: Clear failures let users diagnose an unsupported tool and keep automated scripts from treating a failed run as success.

**Independent Test**: Try to run a missing file, an invalid executable, and a macOS executable without an ARM64 slice, then compare those failures with jq's own filter error.

**Acceptance Scenarios**:

1. **Given** a missing file, an invalid executable, or a macOS binary without an ARM64 slice, **When** the user tries to run it, **Then** Recarve exits with a nonzero status and the diagnostic on standard error identifies the failure.
2. **Given** a macOS ARM64 program that requires a capability Recarve cannot provide, **When** the program reaches that capability, **Then** Recarve reports the execution failure on standard error, identifies the unsupported capability, and exits with a nonzero status.
3. **Given** jq encounters its own compile error, **When** the user runs that filter through Recarve, **Then** the guest's diagnostic and exit status match the native run.

---

### User Story 3 - Verify compatibility against Apple Silicon (Priority: P3)

As a maintainer, I can review native Apple Silicon evidence and see which jq behaviors match on Windows, Linux, and Intel macOS so I can identify compatibility regressions.

**Why this priority**: A common native reference makes host-specific differences visible and gives maintainers evidence for the milestone.

**Independent Test**: Run the reference and compatibility workflows. Inspect the native capture, Linux fixture checks, and the comparison report for every target host. Confirm that a comparison with a known mismatch or missing result reports a failure.

**Acceptance Scenarios**:

1. **Given** the pinned jq release and an Apple Silicon runner, **When** the reference workflow runs, **Then** it publishes the executable, its identity, and the native results of representative jq commands along with results from focused ARM64 execution fixtures. The Linux x86_64 job uses the captured artifacts to compare the selected checks.
2. **Given** the pinned jq release and its matching test sources, **When** the compatibility workflow runs, **Then** it establishes a native Apple Silicon baseline and compares all three target hosts against that baseline using the same executable, test revision, arguments, and inputs.
3. **Given** a target build failure, missing or invalid baseline, timed-out test, or behavioral mismatch, **When** results are reported, **Then** the workflow reports a failure and identifies the affected job, stage, or case. Available logs and results are retained for review.

### Edge Cases

- Empty standard input remains empty, and null-input mode produces the same result as the native command.
- File-backed cases exercise relative paths on each host. A missing input file yields the guest's normal file error and nonzero status. The path spelling in a diagnostic may reflect the path supplied by the caller.
- A nonzero guest exit can be the expected outcome of a negative test. Evaluate it against the corresponding native exit status and streams.
- A test that times out or stops before results are collected is recorded as a failure. A failing upstream group may stop at its first failed check, so its logs reflect the checks that ran.

## Requirements *(mandatory)*

### Functional Requirements

- **FR-001** — Recarve MUST execute the original upstream macOS ARM64 jq 1.8.1 release binary on x86_64 Windows, x86_64 Linux, and Intel macOS. Users MUST be able to run it without rebuilding the guest tool or installing a full macOS guest system.
- **FR-002** — Recarve MUST pass supported command-line arguments and standard input to the guest, preserve standard output and standard error as separate streams, and return the guest's exit status for completed commands.
- **FR-003** — Recarve MUST support the read-only file input used by the compatibility suite, including JSON input, filter files, and file-loading options. Relative paths MUST resolve from the caller's working directory.
- **FR-004** — Recarve MUST return a nonzero status and identify the cause on standard error when it cannot open the executable, cannot recognize it as a supported macOS ARM64 executable, or encounters an unsupported capability required for execution.
- **FR-005** — The `arm64-reference` workflow MUST capture the pinned jq executable and its identifying metadata, native command inputs and outcomes, and focused ARM64 fixture results on Apple Silicon. It MUST publish the evidence and compare selected checks on Linux x86_64.
- **FR-006** — The `jq-compatibility` workflow MUST establish its own native Apple Silicon baseline from the pinned jq executable and matching upstream test revision. All three comparison jobs MUST use the same executable and revision as this baseline.
- **FR-007** — Compatibility verification MUST require all nine upstream test groups to pass on the native runner and on all three targets. For each of the 15 independent CLI cases, it MUST compare standard output and standard error byte for byte and require the same exit status as the validated native run.
- **FR-008** — The workflows MUST provide job summaries and retain available artifacts for diagnosis. The compatibility workflow MUST report failures for invalid or missing baseline evidence, setup failures, timeouts, missing results, and behavioral differences. Reports MUST identify the host and provide case-level outcomes where results were collected.

### Key Entities *(include if feature involves data)*

- **Reference executable** — The unmodified Apple Silicon jq release binary, identified by release version and content checksum. The matching upstream test revision identifies the suite used with it.
- **Test case** — A command and its arguments, input bytes or fixture files, and working directory context. Upstream test groups also define their own pass and fail checks.
- **Native reference** — Evidence from Apple Silicon, including jq binary metadata, representative command outcomes, and focused fixture results. The compatibility workflow records a native baseline for its own full suite.
- **Host comparison report** — The host operating system and architecture, reference identity, test outcomes, and any observed differences. It includes available output logs and exit statuses.

## Success Criteria *(mandatory)*

### Measurable Outcomes

- **SC-001** — On all three target host platforms, a user can run the same published Apple Silicon jq executable, retrieve its version, and transform JSON from both standard input and a file.
- **SC-002** — All 9 upstream groups pass and all 15 independent CLI cases complete with matching output, error output, and exit status on each of the 3 target platforms. Every case completes within its test time limit.
- **SC-003** — The reference run publishes Apple Silicon evidence for version reporting, JSON transformation, raw output, null-input evaluation, and a compile error. The Linux replay passes all selected jq and focused fixture checks.
- **SC-004** — Each target host has a comparison summary. A maintainer reviewing a failed run can identify the affected host and either the first failed setup stage or the failing test cases, with available logs linked from the results.

## Assumptions

- The first milestone covers command-line programs built for macOS ARM64, with jq 1.8.1 as the compatibility target. Broader CLI coverage, graphical applications, full macOS system boot, and other guest architectures are outside this milestone.
- Recarve remains a cross-platform Rust project. The host scope for this milestone is x86_64 Windows, Linux, and Intel macOS. Apple Silicon macOS supplies the native reference.
- Compatibility runs require the pinned upstream binary, matching test sources, access to an Apple Silicon runner, and one runner for each target host. Existing per-case limits are 60 seconds for independent commands and 180 seconds per upstream group. These are test budgets.
- Darling and MVM are design references for macOS application compatibility. Recarve's acceptance evidence comes from its own runs. [Darling](https://github.com/darlinghq/darling), [MVM](https://github.com/Watertube-bilibili/MVM)
- The upstream jq release supplies the first third-party executable used to demonstrate compatibility. [jq 1.8.1 release](https://github.com/jqlang/jq/releases/tag/jq-1.8.1)
