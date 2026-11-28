---
description: "Implementation tasks for the macOS ARM64 CLI milestone"
---

# Tasks: Run macOS ARM64 CLI Tools

**Input** — [Spec](spec.md), [plan](plan.md), [research](research.md), [data model](data-model.md), [CLI contract](contracts/cli.md), [verification contract](contracts/verification.md), and [quickstart](quickstart.md).

**Format** — `- [ ] TNNN [P] [USn] Description with path`. `[P]` identifies work that can proceed alongside the tasks listed in Parallel Examples. Every command runs from the repository root. Use Python 3.12, Rust/Cargo, Git Bash on Windows for commands written in Bash, and `actionlint` for workflow lint. Commands using `gh` require a GitHub CLI session with access to this repository.

**Run IDs** — Use GitHub Actions runs for this repository, recorded by numeric ID. From the Actions page select the specified workflow and confirm the branch and head SHA in the run details. In Bash set the named variable to its numeric ID. Reuse a matching run when available. If a run needs dispatch, use the workflow's manual trigger on the intended remote ref when authorized. For an unavailable runner, missing access, or a remote ref that lacks the intended revision, leave the affected verification task open and record the blocker. Keep run IDs and downloaded evidence in working notes or temporary storage.

## Phase 1 — Setup

- [x] T001 Verify the existing locked Rust project using `Cargo.toml`, `Cargo.lock`, and `src/main.rs`.
  - **Interface** — `fn main() -> ExitCode` and `fn run() -> Result<ExitCode, String>`. This is an environment check with no code edit.
  - **Pattern** — Follow the `Build Recarve` step in `.github/workflows/jq-compatibility.yml` for the locked Cargo invocation and host-specific libclang setup.
  - **Edge cases** — If Cargo is outside PATH, locate the installed toolchain. If CMake, the C compiler, or libclang is unavailable, report the named build dependency. A missing toolchain or dependency is a setup failure. Keep the lockfile intact.
  - **Verify** — `cargo test --locked` must exit 0.
  - **CI evidence** — Workflow run [46155093707](https://github.com/baobaoit/Recarve/actions/runs/46155093707), SHA `5b7b81d81f6dc0a74e9e06315c5a100c3dd3fc63`: locked Cargo tests passed.

## Phase 2 — Foundational Baseline

- [x] T002 Record initial native and target results from `.github/workflows/jq-compatibility.yml` and `scripts/jq_compat.py`.
  - **Interfaces** — `collect(args: argparse.Namespace) -> None` and `summarize(args: argparse.Namespace) -> int` describe the existing call shape. Keep the `native` and `compare` job interfaces and current check limits.
  - **Pattern** — Use the existing `jq-macos-arm64-baseline` download and target report upload steps in `.github/workflows/jq-compatibility.yml`. Follow [quickstart.md](quickstart.md) for local reproduction.
  - **Actions** — Set `BASELINE_RUN_ID` to the initial matrix run for the revision being assessed. Record its SHA, the native job, and results for the Windows, Linux, and Intel macOS jobs. Open the summary and download the native and affected host reports. Match each failing row to the corresponding raw logs.
  - **Data** — Follow [data-model.md](data-model.md) for `Reference executable.release version`, `Reference executable.Mach-O bytes`, `Reference executable.ARM64 architecture`, `Matrix baseline.native Apple Silicon evidence`, and `Matrix baseline.original executable`.
  - **Edge cases** — A failed target job is usable initial evidence if its native baseline is valid and it executed the case. Classify a missing baseline, bad pin, skipped job, runner failure, or timeout by stage before classifying a difference as a runtime bug. Missing comparison evidence leaves parity pending.
  - **Verify** — `gh run view "$BASELINE_RUN_ID" --json headSha,status,conclusion,jobs` must show the intended initial SHA and the terminal status of the native job and every matrix job. Record failures as evidence.
  - **CI evidence** — Baseline run [46155093665](https://github.com/baobaoit/Recarve/actions/runs/46155093665), SHA `5b7b81d81f6dc0a74e9e06315c5a100c3dd3fc63`: native ARM64 ran all 24 cases; all target jobs collected and uploaded reports. Target parity failures are recorded below and in T014–T015.

## Phase 3 — User Story 1 — Run the Apple Silicon release of jq (P1, MVP)

**Goal** — Run the original jq executable on each of the three target hosts through the shared CLI.

**Independent test** — Each host prints the native version and returns `42\n` from both stdin and relative-file input with empty stderr and exit 0. The existing matrix covers file options, stream handling, and negative guest exits.

- [ ] T003 [US1] Reproduce confirmed mismatches from T002 using `scripts/jq_compat.py` and correct the owning runtime function using the exact mapping below.
  - **Interfaces** — For argument forwarding and return status use `src/main.rs`, `fn run() -> Result<ExitCode, String>`. For ARM64 selection use `src/inspect.rs`, `pub(crate) fn arm64_image(bytes: &[u8]) -> Result<(MachOFile64<'_>, &'static str), MachOError>`. For loading and guest startup use `src/executable.rs`, `pub fn run(bytes: &[u8], args: &[OsString]) -> Result<u8, MachOError>`. For stdin and stdout or stderr routing use `src/libsystem.rs`, `fn read_stdio(cpu: &mut Unicorn<'_, RuntimeData>, stream: u64, bytes: &mut [u8]) -> Result<usize, String>` or `fn write_descriptor(cpu: &mut Unicorn<'_, RuntimeData>) -> Result<(), String>`. For file opening use `src/files.rs`, `fn open_file(cpu: &mut Unicorn<'_, RuntimeData>, address: u64) -> Result<u32, i32>`. For canonical path output use `src/path.rs`, `pub fn realpath(cpu: &mut Unicorn<'_, RuntimeData>) -> Result<(), String>`. For formatting use `src/format.rs`, `fn render(cpu: &Unicorn<'_, RuntimeData>, format: u64, mut args: u64) -> Result<Vec<u8>, String>`.
  - **Pattern** — Copy `src/files.rs::open_file` for host I/O error conversion, `src/libsystem.rs::read_stdio` for guest stream behavior, or `src/executable.rs::run` for loader errors. For an isolated regression absent from current coverage, follow the paired environment fixture steps in `.github/workflows/arm64-reference.yml` and keep the native command and replay inputs identical.
  - **Actions** — Start with the first confirmed differing case per host. Use that case's literal arguments and stdin in `scripts/jq_compat.py::CASES` or the failing upstream driver's command from its raw logs. Compare each stream byte for byte and compare exit status. Change only the function that owns the reproduced behavior. If all hosts match, complete with the matching run and no source edit. For a failure outside the listed interfaces, record the host, exact reproducer, expected and actual behavior, and exact owning signature in a follow-up task before editing.
  - **Edge cases** — Cover empty stdin, raw or streaming output, null-input mode, relative file and filter paths, missing files, and guest exits 3 and 7 through the existing cases or a focused native-backed fixture. Preserve guest args and both raw streams on Windows. Correct the cause in the runtime rather than normalizing comparison data or extending time limits.
  - **Verify** — `gh run watch "$RUNTIME_RUN_ID" --exit-status` must pass for the tested revision of `.github/workflows/jq-compatibility.yml` with all 24 rows matching on every target. Set `RUNTIME_RUN_ID` to that matrix run. Reuse T002's run only if its SHA matches the tested revision and all checks pass.
  - **Current evidence** — Run `46155093665` found the direct `uri` case mismatched on all hosts; `src/format.rs::render` now supports `%02X`, and that case matches on Windows, Linux, and Intel macOS in the final reports. The remaining suite mismatches are not all owned by the interfaces listed here; T014 and T015 record their exact reproducers and owners. This task remains open until a matrix run reports 24 matches on every target.

## Phase 4 — User Story 2 — Identify execution failures (P2)

**Goal** — Distinguish Recarve launch and execution errors from jq's own errors.

**Independent test** — The reference replay checks missing, malformed, wrong-architecture, and unsupported inputs. The existing jq compile-error check compares both streams and exit status against Apple Silicon.

- [x] T004 [US2] Add runtime diagnostic fixtures and checks to `.github/workflows/arm64-reference.yml`. Update `src/main.rs`, `src/inspect.rs`, or `src/executable.rs` only if a new check exposes a missing diagnostic.
  - **Interfaces** — `jobs.reference.steps` and `jobs.compare-x86.steps`. Rust boundaries are `fn main() -> ExitCode`, `fn read_file(path: &OsStr) -> Result<Vec<u8>, String>`, `pub(crate) fn arm64_image(bytes: &[u8]) -> Result<(MachOFile64<'_>, &'static str), MachOError>`, and `pub fn run(bytes: &[u8], args: &[OsString]) -> Result<u8, MachOError>`. The ARM64 C fixture uses `int main(void)`.
  - **Pattern** — Follow the native `exit42` compilation and the replay's jq compile-error block in `.github/workflows/arm64-reference.yml` for compiling, recording a nonzero status under `set -euo pipefail`, and saving each stream separately.
  - **Actions** — Before native upload add step ID `step_22_capture_runtime_diagnostic_inputs`. Write `reference/diagnostic-invalid.macho` as plain text, compile `int main(void) { return 0; }` to `reference/diagnostic-x86_64` with `clang -arch x86_64`, and compile `#include <unistd.h>` plus `static uid_t (*volatile guest_getuid)(void) = getuid;` and `int main(void) { (void)guest_getuid(); return 0; }` with `clang -arch arm64 -O0 -Wl,-fixup_chains` to `reference/diagnostic-unsupported`. Confirm `nm -u` lists `_getuid` and the native ARM64 command exits 0. After the jq smoke step add `step_24_check_runtime_diagnostics` in the replay. Run `target/debug/recarve run` separately against the absent `reference/diagnostic-missing` and the three captured inputs. Save `diagnostic-{missing,invalid,x86_64,unsupported}.{out,err,status}` at checkout root. Require nonzero and empty stdout for all four. Match stderr respectively against `recarve:.*cannot read.*diagnostic-missing`, `recarve:.*(Mach-O|magic)`, `recarve:.*ARM64`, and `recarve:.*unsupported.*_getuid`. Retain the jq compile-error parity checks in the preceding step.
  - **Edge cases** — If T003 added support for `_getuid`, use the same fixture with `getppid()` and match `_getppid`, after confirming it is absent in `src/libsystem.rs::symbol_address`. Use an actual x86_64 Mach-O and a real unresolved guest import. A nonzero exit without the cause on stderr fails the check.
  - **Verify** — `actionlint -shellcheck= -pyflakes= .github/workflows/arm64-reference.yml` must exit 0. T010 executes the fixtures on CI.

## Phase 5 — User Story 3 — Verify compatibility against Apple Silicon (P3)

**Goal** — Keep both evidence paths and make missing evidence and setup failures visible in job summaries.

**Independent test** — Local synthetic reports prove the comparison fails cleanly with missing or invalid evidence. On CI, Apple Silicon capture, Linux replay, and the three-host matrix publish their summaries and available artifacts.

- [x] T005 [P] [US3] Add regression tests for the verification contract in `scripts/test_jq_compat.py` against `scripts/jq_compat.py`.
  - **Interfaces** — Define `class SummarizeTests(unittest.TestCase)`, `def write_report(directory: Path, runner: str) -> None` at module level, and `def summarize(self, report: Path, baseline: Path | None) -> tuple[int, str]` to call `jq_compat.summarize` with `argparse.Namespace` while capturing stdout. Use `TemporaryDirectory` for report directories and patch environment variables when testing artifact links.
  - **Pattern** — Build reports from the `results` dict and stream names used by `scripts/jq_compat.py::collect`. Obtain names and pins from `SUITES`, `CASES`, `JQ_SHA256`, and `SOURCE_COMMIT` in that file.
  - **Actions** — Use `Darwin arm64` for native and `Linux x86_64` for target. Create passing fixture reports with one result per name, both CLI stream files, and valid exit statuses. Define `test_valid_reports`, `test_missing_or_invalid_report`, `test_wrong_provenance`, `test_missing_or_invalid_case`, `test_missing_stream`, and `test_timeout_and_mismatch` as `def test_name(self) -> None`. Use subtests for target vs baseline corruption and stdout vs stderr.
  - **Edge cases** — Check a missing JSON file, malformed JSON, non-object JSON, and missing top-level keys. Reject wrong executable hash or source commit even when both reports contain the same wrong value, and a baseline runner other than `Darwin arm64`. Check missing case keys, invalid status, Boolean exit code, a timeout with null exit, a mismatching exit, and different raw bytes including CRLF vs LF. Check that missing or unreadable required stream evidence fails and identifies the case and side, while a present empty stream is valid. For each failure require exit 1, readable summary, available artifact link, and no exception escaping `summarize`. For success require exit 0.
  - **Verify** — `python -m unittest discover -s scripts -p test_jq_compat.py` should show the passing-report test succeed and at least one new failure against the original harness. T006 must make the full suite pass.

- [x] T006 [US3] Validate and summarize incomplete reports in `scripts/jq_compat.py` without changing the report schema. Depends on T005.
  - **Interfaces** — `def summarize(args: argparse.Namespace) -> int`, `def publish(markdown: str) -> None`, and new private `def load_report(directory: Path) -> dict`. Load `directory / "results.json"`; on absent/unreadable files, bad UTF-8 or JSON, non-dict root, missing/empty runner, wrong pins, or a non-dict results map, raise `ValueError` with a reason. In `summarize` catch it per side. Use the valid report's runner or `platform.system()` and `platform.machine()` for the heading when the target report is invalid.
  - **Pattern** — Keep the row order, Markdown rendering and `publish` call in the existing `scripts/jq_compat.py::summarize`. Use the existing `pathlib.Path` file operations for report and stream reads.
  - **Actions** — Load each requested report once. Require `Darwin arm64` for the native report, including native-only mode. Mark invalid top-level evidence visibly in the summary, retain the available artifact link, and fail. When report objects are valid, iterate over `(*SUITES, *CASES)`. Label a missing/malformed record by side and case and continue with later rows. Check `status`, an integer `exit` for completed records (reject bool), null exit for timeout, and numeric nonnegative `seconds`. Require expected native exits (`compile-error`: 3, `exit-status`: 7, all others: 0). Require readable native CLI streams even in native-only mode. With a baseline, read each target CLI stream as bytes and compare only when both reads succeeded. A failed read is a case failure and names the side and file. Count each affected row once and always publish before returning 1 on invalid evidence or mismatch. Return 0 only when all expected rows pass. Keep suite group pass criteria based on completion and exit status.
  - **Data** — Follow [data-model.md](data-model.md) for `Reference executable.SHA-256 checksum`, `Reference executable.matching upstream test revision`, `Test definition.unique test name`, `Test definition.category`, `Matrix baseline.native Apple Silicon evidence`, `Runner report.runner`, `Runner report.binary_sha256`, `Runner report.suite_commit`, `Runner report.results`, `Runner report.status`, `Runner report.exit`, `Runner report.seconds`, `Runner report.<name>.stdout`, `Runner report.<name>.stderr`, `Comparison summary.host`, `Comparison summary.baseline identity`, `Comparison summary.available case comparisons`, and `Comparison summary.artifact links`.
  - **Edge cases** — Handle equal incorrect pins, malformed records, and missing logs without a traceback. Preserve exact byte parity, intentional nonzero native statuses, and the distinction between a missing stream and a present zero-byte file.
  - **Verify** — `python -m unittest discover -s scripts -p test_jq_compat.py` must exit 0.

- [x] T007 [US3] Preserve collected case records across partial collection failures in `scripts/jq_compat.py`. Depends on T006 because both edit that file.
  - **Interfaces** — `def collect(args: argparse.Namespace) -> None`, with new private `def write_results(report: Path, results: dict) -> None`. Write `results.json.tmp` beside `results.json` and replace the latter after the write closes.
  - **Pattern** — Copy the existing report dictionary, UTF-8 JSON formatting, and per-case result assignment in `scripts/jq_compat.py::collect`. Preserve its return and exception behavior.
  - **Actions** — At collector entry, create the report directory and remove any previous `results.json` using `unlink(missing_ok=True)` before checking inputs. After executable checksum and suite revision validation and wrapper creation, write the initial empty case map. After each recorded outcome in either loop, atomically write the updated map. In `scripts/test_jq_compat.py`, add `def test_collect_preserves_partial_results(self) -> None` in `SummarizeTests`. Use mocks for binary checksum, revision, and `jq_compat.run`; return the first suite result and raise `OSError` on the second. Assert the error escapes, the first result survives, the second key is absent, and native summarization returns 1 with the missing case named.
  - **Data** — Follow [data-model.md](data-model.md) for `Test definition.arguments`, `Test definition.input bytes`, `Test definition.working directory`, `Test definition.fixture files`, `Test definition.timeout`, and `Runner report.results` and its lifecycle. Preserve the existing definitions and test budgets.
  - **Edge cases** — Invalid pins must leave no stale report from a previous run. A subprocess launch failure after one or more cases leaves the last complete JSON and available raw logs. A timeout remains a recorded outcome and collection continues.
  - **Verify** — `python -m unittest discover -s scripts -p test_jq_compat.py` must exit 0.

- [x] T008 [P] [US3] Report setup failures in both jobs of `.github/workflows/jq-compatibility.yml`.
  - **Interfaces** — `jobs.native.steps` and `jobs.compare.steps`. Use stable IDs for checkout (`checkout`), Python setup (`python`), source checkout (`source`), and upload (`upload`); native adds `release` and `collect`; compare adds `architecture`, `baseline`, `libclang_mac`, and `libclang_windows`, and keeps `build` and `collect`. Scope identical IDs to their own jobs. Preserve the `collect` and `summarize` CLI arguments from `scripts/jq_compat.py::main`.
  - **Pattern** — Use the existing `BUILD_STATUS` and `COLLECT_STATUS` expressions in `.github/workflows/jq-compatibility.yml` and the step outcome table in `.github/workflows/arm64-reference.yml`.
  - **Actions** — Give each final summary step `if: always()` and map the preceding step outcomes into `env`. In Bash append a heading with `RUNNER_OS` and `RUNNER_ARCH`, an ordered outcome table, and the upload link when available. When Python setup succeeded and a report exists, invoke the corresponding existing harness summary command even if collection failed partway. When either prerequisite is absent, print the affected stage and exit 1. Preserve the job's failing result when any required setup, collect, upload, or comparison step fails. Keep the baseline artifact generated by `native`, `needs: native`, the architecture guard, and the existing three platforms and artifact paths.
  - **Data** — Follow [data-model.md](data-model.md) for `Comparison summary.setup outcome` and `Comparison summary.artifact links`, and [verification.md](contracts/verification.md) for same-run provenance.
  - **Edge cases** — A failed baseline download or source checkout has its own outcome, including when both build and collect were skipped. Skipping a libclang setup step on an unrelated OS is expected. A failed upload leaves a summary with no artifact link. A missing Python setup still produces the Bash stage table.
  - **Verify** — `actionlint -shellcheck= -pyflakes= .github/workflows/jq-compatibility.yml` must exit 0.
  - **CI evidence** — Workflow lint passed in run [46155093707](https://github.com/baobaoit/Recarve/actions/runs/46155093707).

- [x] T009 [US3] Retain Linux replay evidence in `.github/workflows/arm64-reference.yml`. Depends on T004 because both edit that file.
  - **Interfaces** — `jobs.compare-x86.steps`, `actions/upload-artifact@v4`, and its `artifact-url` output. Keep the native `macos-arm64-reference` artifact and the pinned jq capture.
  - **Pattern** — Copy the native `Upload reference results` step in `.github/workflows/arm64-reference.yml` and the target artifact link pattern in `.github/workflows/jq-compatibility.yml`.
  - **Actions** — Immediately before the final replay summary, add `step_25_upload_replay_results` with `if: always()`, artifact name `macos-arm64-reference-linux-replay`, and explicit generated-file globs `*-output.txt`, `*-status.txt`, `x86-stdout.txt`, `write-stdout.txt`, `write-chained.txt`, `memory-rejected.txt`, `memory-error.txt`, `*-output.bin`, `*-empty.bin`, `standard-*.bin`, `process-*.err`, `descriptors.out`, `descriptors.err`, `jq-*.txt`, `jq-*.out`, `jq-*.err`, `jq-*.status`, and `diagnostic-*`. Use `if-no-files-found: ignore`. Keep the existing replay summary anchor, add a replay artifact URL to its environment alongside the native URL, and render each available URL with the correct label.
  - **Data** — Follow [data-model.md](data-model.md) for `Native reference.Apple Silicon runner`, `Native reference.executable identity`, `Native reference.Mach-O metadata`, `Native reference.representative jq inputs and outcomes`, and `Native reference.focused fixture binaries and outcomes`. Linux consumes that same reference artifact.
  - **Edge cases** — Retain partial output when a replay check fails. When a failure precedes any replay output, publish the summary without a replay link. Keep raw streams separate and exclude downloaded inputs and build outputs.
  - **Verify** — `actionlint -shellcheck= -pyflakes= .github/workflows/arm64-reference.yml` must exit 0.
  - **CI evidence** — Workflow lint passed in run [46155093707](https://github.com/baobaoit/Recarve/actions/runs/46155093707); the final-SHA replay run uploaded `macos-arm64-reference-linux-replay` (run [46155093698](https://github.com/baobaoit/Recarve/actions/runs/46155093698)).

## Phase 6 — Polish and Cross-Cutting Verification

- [x] T010 [P] Verify `.github/workflows/arm64-reference.yml` at the final implementation SHA.
  - **Interfaces** — `jobs.reference` and `jobs.compare-x86`. This is a CI verification task with no source edit or new signature.
  - **Pattern** — Use the reference workflow and [quickstart.md](quickstart.md) CI steps already in the repository.
  - **Actions** — Set `REFERENCE_RUN_ID` to the reference run for the final SHA. Check both jobs, jq and fixture outcomes, all four negative diagnostics, and the native and replay artifact links. Record the verified run URL.
  - **Edge cases** — A successful native capture alone leaves this task open. A run for a different SHA or with a missing/skipped replay cannot satisfy the gate.
  - **Verify** — `gh run watch "$REFERENCE_RUN_ID" --exit-status` must exit 0 with both required jobs successful.
  - **CI evidence** — Reference run [46155093698](https://github.com/baobaoit/Recarve/actions/runs/46155093698), SHA `5b7b81d81f6dc0a74e9e06315c5a100c3dd3fc63`: both jobs and diagnostic checks passed; native and Linux replay artifacts were uploaded.

- [ ] T011 [P] Verify `.github/workflows/jq-compatibility.yml` at the same final implementation SHA as T010.
  - **Interfaces** — `jobs.native`, `jobs.compare`, and `scripts/jq_compat.py::summarize(args: argparse.Namespace) -> int`. This is a CI verification task with no source edit.
  - **Pattern** — Use the published comparison summaries and per-run artifacts from `.github/workflows/jq-compatibility.yml`.
  - **Actions** — Set `FINAL_MATRIX_RUN_ID` to the final matrix run. Check the native summary for 24 passes and each of the three x86_64 summaries for 24 matches. Verify links to available raw logs and confirm all jobs used the expected identity. Record the verified run URL.
  - **Edge cases** — Do not count a failed, skipped, cancelled, or absent job as passing. A different revision, stale artifact, or missing row leaves the milestone open.
  - **Verify** — `gh run watch "$FINAL_MATRIX_RUN_ID" --exit-status` must exit 0 with the native job and all three comparison jobs successful.
  - **CI evidence** — Run [46155093665](https://github.com/baobaoit/Recarve/actions/runs/46155093665) on the same SHA as T010: native passed all 24 cases. The target summaries had 15/24 Windows matches, 16/24 Linux matches, and 16/24 Intel macOS matches; each target job failed, so this task remains open.

- [x] T012 [P] Verify Rust formatting for `src/main.rs`, `src/inspect.rs`, `src/executable.rs`, and any Darwin modules edited in T003 or T004.
  - **Interfaces** — Verify the workspace with Cargo. This task adds no signatures or source files.
  - **Pattern** — Use the formatting check in `AGENTS.md`.
  - **Edge cases** — Scope formatting fixes to edited Rust files. Do not mix formatting churn with runtime corrections.
  - **Verify** — `cargo fmt --all -- --check` must exit 0.
  - **CI evidence** — `cargo +stable fmt --all -- --check` passed in run [46155093707](https://github.com/baobaoit/Recarve/actions/runs/46155093707) on SHA `5b7b81d81f6dc0a74e9e06315c5a100c3dd3fc63`.

- [x] T013 [P] Run Cargo tests after the runtime changes in `src/main.rs`, `src/inspect.rs`, `src/executable.rs`, and the Darwin modules edited by T003 or T004.
  - **Interfaces** — Cargo's test entry point for the existing `recarve` binary crate in `Cargo.toml`. This task adds no signatures or files.
  - **Pattern** — Use the locked test invocation in `AGENTS.md` and the toolchain identified by T001.
  - **Edge cases** — A build error or test failure leaves this verification task open. Keep the same lockfile and use T010–T011 for guest behavior evidence even if Cargo reports zero test cases.
  - **Verify** — `cargo test --locked` must exit 0.
  - **CI evidence** — Locked Cargo tests passed in run [46155093707](https://github.com/baobaoit/Recarve/actions/runs/46155093707) on SHA `5b7b81d81f6dc0a74e9e06315c5a100c3dd3fc63`.

- [ ] T014 [US1] Implement the missing Darwin imports reproduced by `jq-compatibility` run `46155093665`.
  - **Interfaces** — Add bridge handlers in `src/libsystem.rs` with signature `fn perror(cpu: &mut Unicorn<'_, RuntimeData>) -> Result<(), String>`, `fn strerror(cpu: &mut Unicorn<'_, RuntimeData>) -> Result<(), String>`, `fn strptime(cpu: &mut Unicorn<'_, RuntimeData>) -> Result<(), String>`, and `fn qsort(cpu: &mut Unicorn<'_, RuntimeData>) -> Result<(), String>`. Register them through `pub fn symbol_address(name: &[u8]) -> Option<u64>` and expand the bridge array in `pub fn install(cpu: &mut Unicorn<'_, RuntimeData>) -> Result<(), String>` from `[(u64, Bridge); 68]` to `[(u64, Bridge); 72]`.
  - **Pattern** — Follow `src/libsystem.rs::install_bridge` for guest callback installation, `src/errno.rs::fail_io` for errno conversion, and `src/memory.rs::compare` for guest-memory access. Keep all guest pointers and callback arguments validated with existing memory helpers.
  - **Actions** — Handle the Windows `mantest` first-case error `_perror`; Windows `utf8test` and `shtest` errors `_strerror`; Linux and Intel macOS `optionaltest` error `_strptime`; and Linux and Intel macOS `onigtest` error `_qsort`. Keep the upstream command and pinned jq binary unchanged; use the uploaded run report as the reproducer and compare exit code and both streams against the Apple Silicon baseline.
  - **Edge cases** — Cover null `perror` prefixes and unmapped errno values; return a guest-readable, NUL-terminated `strerror` string; make `strptime` return the correct end pointer or null for malformed input; handle `qsort` counts 0 and 1, zero-sized elements, comparator errors, and guest-memory bounds without leaving stale CPU state.
  - **Verify** — `gh run watch "$RUNTIME_RUN_ID" --exit-status` must exit 0 with all 24 rows matching on Windows, Linux, and Intel macOS.

- [ ] T015 [US1] Resolve ARM64 jq suite instruction-limit and runtime timeout mismatches without weakening the harness timeout.
  - **Interfaces** — Inspect `src/executable.rs::run(bytes: &[u8], args: &[OsString]) -> Result<u8, MachOError>`, `src/executable.rs::call_guest(cpu: &mut Unicorn<'_, RuntimeData>, pc: u64, context: &str) -> Result<Option<Termination>, MachOError>`, and `scripts/jq_compat.py::run(command, cwd, env, stdin, report, name, timeout)` (`def run(command, cwd, env, stdin, report, name, timeout):` in source).
  - **Pattern** — Follow `src/executable.rs::call_guest` for guest termination and error reporting, and `scripts/jq_compat.py::run` for the existing bounded suite execution and timeout reporting.
  - **Actions** — Reproduce Linux and Intel macOS `mantest`, `jqtest`, `base64test`, `uritest`, and `manonigtest` failures that report `LC_MAIN did not return within the instruction limit`; reproduce the Linux and Intel `shtest` timeout at the existing 180-second suite limit. Identify whether each failure is a guest-runtime loop, excess instruction budget, or harness behavior before changing code. Keep `suite_timeout` at 180 seconds and preserve a finite guest instruction safeguard.
  - **Edge cases** — A valid long-running guest must complete under a bounded budget; an infinite loop must still fail deterministically; timed-out processes must be terminated and reported as timed out; preserve partial reports and stdout/stderr for later cases.
  - **Verify** — `gh run watch "$RUNTIME_RUN_ID" --exit-status` must exit 0 with all 24 rows matching on Windows, Linux, and Intel macOS.

## Dependencies & Execution Order

```text
T001 → T002
T002 → T003 → T004 → T009 → T010
T002 → T005 → T006 → T007 → T011
T002 → T008 → T011
T003 + T004 + T007 + T008 + T009 → final SHA → T010 and T011
T003 + T004 → T012 and T013
```

T004 follows T003 to avoid conflicting edits and to confirm the unsupported symbol on the final runtime. T006 and T007 are sequential Python harness changes. T008 uses stable CLI arguments, so its YAML can be prepared alongside T005–T007. The final CI runs must use the same revision.

## Parallel Examples

| Story | Parallel example |
| --- | --- |
| US1 | Review the already collected Linux, Windows, and Intel macOS reports independently. Reproduce each discrepancy before assigning an edit to a specific shared module. |
| US2 | Review the native input generation and the replay assertions independently. Apply them together in T004 because they modify one workflow file. |
| US3 | Work on T005 in `scripts/test_jq_compat.py` and T008 in `.github/workflows/jq-compatibility.yml` at the same time. T010 and T011 can verify the final SHA concurrently. |

## Implementation Strategy

1. Run T001 and T002 to establish the baseline. Complete US1 first for the jq CLI MVP.
2. Verify that the runtime distinguishes its own failures from guest failures in US2.
3. Finish US3's reporting and retained evidence. Run final reference, matrix, formatting, and Cargo test gates.
4. Mark the milestone complete once both workflows pass on the final SHA and the documented evidence is available.

