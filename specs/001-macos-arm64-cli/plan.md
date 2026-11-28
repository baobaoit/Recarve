# Implementation Plan: Run macOS ARM64 CLI Tools

**Branch**: `recarve/arm64-probe` | **Date**: 2026-11-28 | **Spec**: [Feature specification](spec.md)

**Input**: `specs/001-macos-arm64-cli/spec.md`

## Summary

Run the unmodified macOS ARM64 release of jq 1.8.1 on Windows x86_64, Linux x86_64, and Intel macOS. Use the existing Rust Mach-O execution path and bring observed differences into parity with native Apple Silicon behavior. Keep the focused reference workflow and full matrix as the acceptance evidence.

## Technical Context

| Area | Decision |
| --- | --- |
| Language and version | Rust 2024 for the runtime. Python 3.12 and Bash for the existing compatibility workflow. |
| Dependencies | Locked Cargo build with `object` 0.41, `unicorn-engine` 2.1.5 (AArch64), `getrandom` 0.3, and `libm` 0.2. Building Unicorn requires C tooling, CMake, and libclang. |
| Storage | Local guest input files and CI artifacts containing the native binary, fixture data, raw streams, and JSON reports. |
| Testing | `cargo fmt --all -- --check`, `cargo test --locked`, native Apple Silicon capture with Linux x86_64 fixture replay, and native-baseline matrix comparison on all three x86_64 hosts. |
| Target platforms | Windows x86_64, Linux x86_64, Intel macOS. Apple Silicon macOS is the native reference. |
| Project type | Cross-platform CLI runtime for macOS ARM64 executables. |
| Performance | Use existing 60-second CLI case and 180-second upstream group limits as acceptance budgets. |
| Constraints | Use the original published executable and pinned source for the upstream drivers. Preserve guest arguments, the two output streams, and exit status. |
| Scope | Nine upstream groups, 15 independent CLI cases, existing focused reference fixtures, and runtime failure diagnostics. |

## Constitution Check

**Before research** — The constitution file contains template placeholders and defines no ratified gates. The repository guidelines supply the working checks. Use the locked build, keep guest behavior in the appropriate Darwin module, and validate guest changes against native ARM64 behavior.

**After design** — The plan uses the existing shared Rust entry point, reuses the guest memory and errno helpers when relevant, retains both workflows, and requires a named native-backed fixture for new guest behavior where existing cases do not isolate the regression. No exception to the repository guidelines is required.

## Project Structure

### Documentation (this feature)

```text
specs/001-macos-arm64-cli/
├── spec.md
├── plan.md
├── research.md
├── data-model.md
├── quickstart.md
├── contracts/
│   ├── cli.md
│   └── verification.md
└── checklists/requirements.md
```

### Source Code (repository root)

```text
Cargo.toml
Cargo.lock
src/
├── main.rs          # CLI dispatch and exit status
├── inspect.rs       # Mach-O parsing and ARM64 slice selection
├── executable.rs    # Segment loading, fixups, stack, and guest execution
├── libsystem.rs     # Darwin import dispatch and standard streams
├── files.rs        # Read-only file operations
├── path.rs         # Darwin path handling
├── format.rs       # Guest format strings
├── process.rs      # Guest termination and callbacks
├── memory.rs       # Guest memory helpers
└── errno.rs        # Darwin error values
scripts/jq_compat.py
.github/workflows/
├── arm64-reference.yml
└── jq-compatibility.yml
```

**Structure Decision** — Extend existing modules and workflow entry points. Use the code paths above to localize discrepancies established by the native evidence.

## Delivery and Verification

| Scope | Implementation approach | Acceptance evidence |
| --- | --- | --- |
| FR-001–FR-003 | Collect a fresh native baseline and run all targets. Reproduce discrepancies with the smallest existing case or a focused fixture. Correct the responsible loader, stream, format, or file behavior in the shared runtime. | Version, stdin and file smoke cases pass on all hosts. The full suite demonstrates argument, stream, and exit parity. |
| FR-004 | Exercise the existing CLI diagnostic path with missing, invalid, and wrong-architecture inputs and a fixture that reaches an unsupported capability. Keep jq's own errors on the guest path. | Each launch or execution failure reports a cause on stderr and exits nonzero. The jq compile error matches the native result. |
| FR-005 | Preserve the Apple Silicon capture and Linux replay. Add a named native fixture for a guest behavior change when the existing coverage cannot detect its regression. Retain available replay evidence as well as native artifacts. | Fixture and smoke checks pass with the native evidence available in the reference workflow. |
| FR-006–FR-007 | Keep the native baseline in the same matrix run. Validate the executable checksum and source revision before accepting comparisons. | All nine groups pass natively and on every target. Each of the 15 independent CLI cases matches both streams and exit status within the test limit. |
| FR-008 | Validate available baseline, case, and stream records before comparing. Publish failed setup stages or affected cases, return a failing status, and retain available evidence. | Exercise missing or invalid baseline, missing case or stream, timeout, and mismatch with controlled reports. Confirm per-host summaries and links in the matrix. |

Proceed from [research](research.md) and the [data model](data-model.md) to the [CLI contract](contracts/cli.md), [verification contract](contracts/verification.md), and [quickstart](quickstart.md). The initial matrix establishes the current compatibility status.
