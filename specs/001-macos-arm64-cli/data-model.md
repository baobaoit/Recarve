# Data Model: Run macOS ARM64 CLI Tools

The runtime uses transient guest process state. The verification workflows exchange files as artifacts.

| Entity | Fields and relationships | Validation |
| --- | --- | --- |
| Reference executable | Release version, Mach-O bytes, SHA-256 checksum, ARM64 architecture, matching upstream test revision. One executable is shared across the reference and matrix workflows. | The release is jq 1.8.1. A matrix comparison uses byte-identical executables and the same source revision on every runner. |
| Test definition | Unique test name within a report, category (upstream group or independent CLI case), arguments, input bytes, working directory and any fixture files, and timeout. | The matrix includes nine group definitions and 15 independent definitions. The inputs and working directory layout are equivalent across runs. |
| Native reference | Apple Silicon runner, executable identity, Mach-O metadata, representative jq inputs and outcomes, focused fixture binaries and outcomes. | Capture on macOS ARM64. The Linux replay consumes the artifact from the same reference run. |
| Matrix baseline | Native Apple Silicon evidence for each matrix definition, the executable checksum and test source identity, and the original executable in the baseline artifact. | All required native results are present and completed with the expected status. The statuses for the compile-error and explicit exit cases are 3 and 7. All other cases and groups expect 0. |
| Runner report | `results.json` with `runner`, `binary_sha256`, `suite_commit`, and `results` keyed by test name. Each result records `status`, `exit`, and `seconds`. Per-test files `<name>.stdout` and `<name>.stderr` store raw streams. | A completed result has a process exit code. A timeout has no exit code and fails the gate. Required CLI stream files must be available to establish byte parity. |
| Comparison summary | One host and its baseline identity, setup outcome, available case comparisons, and artifact links. | The comparison passes only with valid provenance, passing groups, and complete matching CLI results. |

A test starts pending, then completes with an exit code or times out. Setup can fail before a test starts or stop collection partway through the suite. A comparison validates the evidence it has, then records a match, mismatch, timeout, missing evidence, or setup failure as applicable. The [verification contract](contracts/verification.md) defines the gate.
