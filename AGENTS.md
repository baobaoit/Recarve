# Repository Guidelines

## Project Structure

Recarve is a Rust 2024 CLI for inspecting and running macOS ARM64 Mach-O programs on x86_64 hosts using Unicorn. The CLI entry point is `src/main.rs`. Mach-O inspection lives in `src/inspect.rs`, and loading and fixups live in `src/executable.rs`. Darwin imports are dispatched through `src/libsystem.rs`, with guest behavior split into modules such as `src/files.rs`, `src/heap.rs`, `src/memory.rs`, and `src/process.rs`. The jq compatibility and benchmark harnesses are `scripts/jq_compat.py` and `scripts/jq_benchmark.py`. Workload definitions and the input generator live in `benchmarks/jq/`.

## Build and Run

- `cargo build --release --locked` builds the optimized CLI using the committed lockfile. Building Unicorn from source requires a C toolchain, CMake, and libclang.
- Cargo uses the vendored `unicorn-engine-sys` 2.1.5 with a patch that counts instructions in translated ARM64 code. See [vendor/README.md](vendor/README.md) for the upstream source and patch. Recheck instruction-limit and callback behavior when updating Unicorn or the patch.
- `cargo run --locked -- inspect ./jq-macos-arm64` shows Mach-O metadata. Add `--imports` immediately after `inspect` to list imported symbols instead.
- `cargo run --locked -- run ./jq-macos-arm64 --version` runs the guest executable and passes it the version flag.
- `cargo fmt --all -- --check` checks Rust formatting. Run `cargo fmt --all` to apply it.

## Coding Style

Use four-space indentation. Follow standard Rust naming with `snake_case` for modules and functions, `UpperCamelCase` for types, and `SCREAMING_SNAKE_CASE` for constants. Keep guest behavior in the relevant module and use the existing Darwin errno and guest-memory helpers when extending a bridge.

Prefer safe Rust and existing Unicorn guest-memory APIs. Use checked arithmetic for guest addresses, lengths, alignment, and allocation sizes. Preserve memory permissions, range limits, zero-length behavior, and overlapping-copy semantics. Keep allocation ownership consistent on failure, especially when `realloc` cannot allocate a replacement.

Bridge changes must preserve the Darwin ABI, errno, partial I/O, stream ordering, guest callbacks, and termination behavior. Keep error propagation explicit and avoid introducing panics for malformed guest input or recoverable host failures. Add dependencies or unsafe code only when the change requires them and document the reason.

## Testing

Run `cargo test --locked` for Cargo test targets. Behavioral coverage comes from the ARM64 reference workflow, which compares native Apple Silicon fixtures with emulated results, and the jq 1.8.1 compatibility matrix, which compares the native baseline with Linux, Windows, and Intel macOS runs. For a guest behavior change, use a descriptively named fixture and check the relevant return value, output, or exit status against the native result. Run `python scripts/jq_compat.py collect --help` for local harness arguments. The repository sets no numeric coverage threshold.

Run `python -m unittest discover -s scripts -p "test_*.py"` when changing the Python harnesses. Add focused regression coverage for changed behavior, including failure paths and guest-memory boundaries. Report checks that could not run and the concrete missing prerequisite.

## Performance Work

- Use the active feature specification for acceptance thresholds. `python scripts/jq_benchmark.py --help` lists the implemented `calibrate`, `freeze`, `collect`, and `summarize` commands. Follow the [jq performance quickstart](specs/002-optimize-jq-performance/quickstart.md) for inputs, reports, and local commands.
- Use `.github/workflows/jq-performance.yml` for cross-host calibration and `.github/workflows/jq-rolling.yml` for exploratory Linux comparisons. Use paired batches with a frozen manifest and compatibility evidence to evaluate acceptance.
- Record an immutable pre-change runtime revision, calibrate representative workloads, and freeze their inputs and limits before runtime optimization. Profile release builds to select changes and keep diagnostic instrumentation outside acceptance timings.
- Compare host-native x86_64 jq, baseline Recarve, and candidate Recarve on the same host with the same jq release and equivalent inputs, environment, and output handling. Use isolated locked release builds with recorded toolchain and executable identities.
- Preserve instruction limits, guest-memory checks, allocation bounds, and observable I/O behavior during optimization. Measure startup separately from processing throughput and verify stdout, stderr, and exit status before accepting timing results.
- Retain raw samples, peak-memory metric definitions, failures, and incomplete results. Apply the feature's stability and regression rules independently on Windows, Linux, and Intel macOS. A completed benchmark run establishes a speedup only when its measured acceptance gates pass.
- When running reusable workflows for multiple runtime revisions, pass explicit checkout refs and use distinct artifact names for each revision and attempt. Define concrete report field names, types, and required/optional rules in the data model and contract before implementing report producers and readers.

## Feature Planning

Use `.specify/feature.json` and the Spec Kit prerequisite scripts to locate the active feature independently of the current Git branch. Keep `spec.md`, `plan.md`, `tasks.md`, and contracts consistent when changing requirements or interfaces. Treat unfilled constitution placeholders as template content.

## Commits and Pull Requests

Use short, imperative commit subjects, following examples such as “Support read-only Darwin file input for jq.” In the PR description, explain the behavior change, report the checks you ran, and link the related issue if one exists. Include relevant workflow results or CLI output when behavior changes.

<!-- CODEGRAPH_START -->
## CodeGraph

In repositories indexed by CodeGraph (a `.codegraph/` directory exists at the repo root), reach for it BEFORE grep/find or reading files when you need to understand or locate code:

- **MCP tool** (when available): `codegraph_explore` answers most code questions in one call — the relevant symbols' verbatim source plus the call paths between them, including dynamic-dispatch hops grep can't follow. Name a file or symbol in the query to read its current line-numbered source. If it's listed but deferred, load it by name via tool search.
- **Shell** (when the CLI is installed): `codegraph explore "<symbol names or question>"` prints the same output.

In Work Mode, run the CLI with `DO_NOT_TRACK=1 CODEGRAPH_TELEMETRY=0 CODEGRAPH_NO_UPDATE_CHECK=1` set. The CLI can be installed in a user-writable npm prefix, such as `npm install -g --prefix ~/.local @colbymchenry/codegraph`. Use the binary at `~/.local/bin/codegraph` if it is outside PATH. Check `codegraph telemetry status` before using the index. Run `codegraph sync` if sources have changed. Prefer `codegraph callers <symbol>` for call sites and `codegraph node <symbol>` for one definition. Use `explore` when you need multiple related definitions.

If there is no `.codegraph/` directory, indexing needs the user's authorization. If CodeGraph is unavailable, use targeted `rg` queries and read the matching sections.
<!-- CODEGRAPH_END -->
