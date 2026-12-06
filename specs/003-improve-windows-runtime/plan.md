# Implementation Plan: Improve Windows Runtime Performance and Compatibility

**Branch**: `test` | **Feature directory**: `003-improve-windows-runtime` | **Date**: 2026-12-06 | **Spec**: [spec.md](spec.md)

## Summary

Freeze a correctness-checked Windows x86_64 benchmark suite against pre-change commit `918be47e80a46d24c0d1414d5da8dbdeac58cc53`. Use separate diagnostic runs to rank bridge costs, then compare isolated resource and computation trials against the appropriate controls. Expand Windows path, descriptor, file write and directory operation compatibility, and validate one additional upstream macOS ARM64 CLI workflow after jq compatibility passes.

## Technical Context

| Area | Design |
|---|---|
| Language and tools | Rust 2024, the benchmark workflows' Rust 1.90.0 build toolchain and Python 3.12, plus a C compiler, CMake and libclang for Unicorn. Compile native reference fixtures with Apple Clang and record its version. |
| Dependencies | Existing `object`, `libc`, and vendored ARM64 Unicorn 2.1.5 with the instruction-count patch. Reuse Windows process accounting from the jq runner. Review any new Windows API binding or unsafe code where it is needed. |
| Storage | Versioned case definitions, deterministic inputs, pinned asset and reference hashes, and JSON plus raw stream files in run artifacts. |
| Testing | Locked Cargo and Python harness checks, ARM64 native fixtures and replay, jq compatibility matrix, and paired Windows release benchmarks. |
| Target platforms | Windows x86_64 for performance and new resource workflows. Linux x86_64 and Intel macOS for regression checks. Apple Silicon for native Darwin references. |
| Performance goals | Per-case elapsed time and peak-memory comparisons in two paired Windows batches. Use the feature's 10% time, 20% peak-memory and repeatability rules. Report startup and computation separately. |
| Constraints | Keep limits finite and equal for compared Recarve roles. Preserve guest permissions, memory bounds, allocation ownership, Darwin ABI, error semantics, stream ordering, callbacks and termination. Build, fixture preparation, and probing occur outside acceptance intervals. |
| Scope | jq 1.8.1, at least two allocation-heavy fixtures, one compute-heavy fixture, Windows resource fixtures, and one additional application workflow. |

## Constitution Check

**Before research:** Pass. The constitution contains unfilled template text. Apply the repository guidelines in [AGENTS.md](../../AGENTS.md) and the feature's acceptance criteria.

**After design:** Pass. The benchmark contract records immutable revisions, toolchains, identities and frozen inputs, and keeps diagnostics separate from acceptance timing. The resource contract specifies observable behavior and native reference coverage. Candidate adoption requires the per-case Windows gates and three-host compatibility evidence. Host memory and execution changes are experiments with explicit adoption gates.

## Project Structure

```text
specs/003-improve-windows-runtime/
├── spec.md
├── plan.md
├── research.md
├── data-model.md
├── quickstart.md
└── contracts/
    ├── windows-benchmark.md
    └── windows-resources.md
```

```text
src/
├── path.rs, environment.rs, errno.rs  # Guest paths, root configuration, errors
├── files.rs, libsystem.rs            # File, descriptor and stream behavior
├── memory.rs, heap.rs                # Cost probes and isolated resource trials
└── executable.rs                    # Guest run boundaries and execution trials
scripts/
├── benchmark_process.py              # Reusable subprocess and metrics adapter
├── jq_compat.py                      # Existing jq suite collection
└── windows_benchmark.py              # Planned Windows suite entry point
benchmarks/
├── jq/                              # Existing workloads and generator
└── windows/                         # Planned suite, fixtures and references
tests/unicorn_instruction_count.rs    # Instruction limit and callback probes
.github/workflows/                     # Native references and per-revision replay
```

Keep runtime changes in the existing Rust modules. Reuse the jq harness's subprocess facilities while keeping the Windows manifest, report and acceptance gates independent of feature 002.

## Phase 0: Research

See [research.md](research.md) for the benchmark measurement design, path resolution, diagnostic boundaries, safe trial choices and application selection gate.

## Phase 1: Design and implementation sequence

| Order | Work | Evidence required before moving on |
|---|---|---|
| 1. Windows baseline | Prepare the suite and Apple Silicon references. Verify the versioned calibration report, freeze the suite, and collect both baseline batches on the pinned Windows runtime before changing it. Freeze the expected cross-host compatibility inventory before baseline replay. | Every fixed case has correct output, valid timing and peak memory, with same-machine native jq comparisons where applicable. Every existing compatibility case has an observed baseline result. |
| 2. Profile and trial resource operations | Measure counts and exclusive time in a separate diagnostic build. Freeze the high-cost operation and case links before candidate timing. Trial measured opportunities, including host-backed guest memory and allocation alternatives, using uninstrumented paired comparisons. | Each trial records correctness, host-call and mapping costs where applicable, elapsed time, peak memory and an adoption decision with evidence. |
| 3. Fix Windows resource behavior | Add explicit root mapping through the shared path resolver. Extend the file bridge for writable descriptors, create, truncate, append, directory creation, file rename, and file deletion. Keep standard-stream redirection and use native reference fixtures for each operation. Check named-entry link behavior and both endpoints of mapped renames. Capture and replay a baseline failure for a documented workflow. | At least one documented workflow gap closes. File and directory changes, rejected operations, and redirected streams are verified against native references and Windows mapping cases. Previously passing behavior remains compatible. |
| 4. Evaluate guest computation | Measure the compute fixture separately. Compare any execution trial with a control that has identical resource behavior and execution limits, and evaluate the remaining cost on the integrated runtime. | A separate timing comparison and evidence-backed decision on further guest execution work. |
| 5. Validate the next CLI and integrated runtime | After jq passes Windows compatibility, confirm and pin the upstream application, capture native success and expected failure, then replay on Windows. Compare the combined runtime against the original baseline. Reuse the three-host jq matrix and extend ARM64 fixture replay to cover applicable shared bridges on Windows and Intel macOS in addition to the existing Linux replay. | The combined candidate improves an elapsed-time case exercising a high-cost operation. Both paired batches and all correctness and cross-host regression gates pass. |

The [data model](data-model.md) defines evidence fields. The [benchmark contract](contracts/windows-benchmark.md) and [resource contract](contracts/windows-resources.md) define the interfaces and gate calculations. The [quickstart](quickstart.md) gives the validation sequence.

## Complexity Tracking

No constitution exceptions required.
