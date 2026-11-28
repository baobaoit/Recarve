# Repository Guidelines

## Project Structure

Recarve is a Rust 2024 CLI for inspecting and running macOS ARM64 Mach-O programs on x86_64 hosts using Unicorn. The CLI entry point is `src/main.rs`. Mach-O inspection lives in `src/inspect.rs`, and loading and fixups live in `src/executable.rs`. Darwin imports are dispatched through `src/libsystem.rs`, with guest behavior split into modules such as `files.rs`, `memory.rs`, and `process.rs`. The workflows in `.github/workflows/` build or download test fixtures. The jq compatibility harness is `scripts/jq_compat.py`.

## Build and Run

- `cargo build --release --locked` builds the optimized CLI using the committed lockfile. Building Unicorn from source requires a C toolchain, CMake, and libclang.
- `cargo run --locked -- inspect ./jq-macos-arm64` shows Mach-O metadata. Add `--imports` immediately after `inspect` to list imported symbols instead.
- `cargo run --locked -- run ./jq-macos-arm64 --version` runs the guest executable and passes it the version flag.
- `cargo fmt --all -- --check` checks Rust formatting. Run `cargo fmt --all` to apply it.

## Coding Style

Use four-space indentation. Follow standard Rust naming with `snake_case` for modules and functions, `UpperCamelCase` for types, and `SCREAMING_SNAKE_CASE` for constants. Keep guest behavior in the relevant module and use the existing Darwin errno and guest-memory helpers when extending a bridge.

## Testing

Run `cargo test --locked` for Cargo test targets. Behavioral coverage comes from the ARM64 reference workflow, which compares native Apple Silicon fixtures with emulated results, and the jq 1.8.1 compatibility matrix, which compares the native baseline with Linux, Windows, and Intel macOS runs. For a guest behavior change, use a descriptively named fixture and check the relevant return value, output, or exit status against the native result. Run `python scripts/jq_compat.py collect --help` for local harness arguments. The repository sets no numeric coverage threshold.

## Commits and Pull Requests

Use short, imperative commit subjects, following examples such as “Support read-only Darwin file input for jq.” In the PR description, explain the behavior change, report the checks you ran, and link the related issue if one exists. Include relevant workflow results or CLI output when behavior changes.

<!-- CODEGRAPH_START -->
## CodeGraph

In repositories indexed by CodeGraph (a `.codegraph/` directory exists at the repo root), reach for it BEFORE grep/find or reading files when you need to understand or locate code:

- **MCP tool** (when available): `codegraph_explore` answers most code questions in one call — the relevant symbols' verbatim source plus the call paths between them, including dynamic-dispatch hops grep can't follow. Name a file or symbol in the query to read its current line-numbered source. If it's listed but deferred, load it by name via tool search.
- **Shell** (always works): `codegraph explore "<symbol names or question>"` prints the same output.

If there is no `.codegraph/` directory, skip CodeGraph entirely — indexing is the user's decision.
<!-- CODEGRAPH_END -->
