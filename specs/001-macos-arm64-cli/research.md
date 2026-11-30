# Research: Run macOS ARM64 CLI Tools

## Runtime and compatibility boundary

- **Decision** — Keep the Rust CLI, `object` Mach-O parsing, Unicorn AArch64 execution, and existing Darwin bridges. Use Darling and MVM as design references. [Darling](https://github.com/darlinghq/darling) · [MVM](https://github.com/Watertube-bilibili/MVM) · [Unicorn](https://github.com/unicorn-engine/unicorn)
- **Rationale** — Recarve already selects an ARM64 image, maps the executable and supported fixups, enters the guest with its argument vector, and dispatches supported imports to Rust handlers. The jq release exercises that full path. Active unsupported imports already have a diagnostic path.
- **Alternatives considered** — A guest boot image would expand the environment and deployment scope. A host-native jq substitution would bypass the Mach-O execution path the milestone measures.

## Cross-host discrepancies

- **Decision** — Reproduce each observed mismatch with the same binary, arguments, input bytes, and relative working directory layout. Fix loader issues in the loader and Darwin behavior in the existing guest bridge that owns it.
- **Rationale** — `src/main.rs` already forwards guest arguments and statuses. `src/files.rs` and `src/path.rs` own read-only file and path operations. On Windows the harness already disables Git Bash argument conversion for guest arguments. Investigate guest-visible path spelling, format output, or instruction budget only when the evidence points there.
- **Alternatives considered** — Host-specific guest behavior in the CLI or normalization of output in the harness would weaken the shared execution and parity contracts.

## Native evidence and compatibility gate

- **Decision** — Keep the native capture and Linux fixture replay in `arm64-reference`. Keep a separate native baseline in `jq-compatibility`, shared by all three comparison jobs in that run. Pin jq 1.8.1 by executable checksum and source revision. [Upstream release](https://github.com/jqlang/jq/releases/tag/jq-1.8.1)
- **Rationale** — Focused fixtures help locate a regression. The matrix tests the published binary under the same upstream drivers on every host. The drivers already judge their own outcomes. The independent cases exercise raw byte parity and exit status.
- **Alternatives considered** — A checked-in baseline would need separate provenance and refresh rules. A Linux-only run cannot establish Windows or Intel macOS parity.

## Incomplete evidence and failures

- **Decision** — Preserve the harness's collect-then-summarize flow. Ensure missing or malformed baseline data, missing case records or logs, and setup failures produce an explicit failing summary with the available evidence.
- **Rationale** — Today the collector writes per-case logs and the summary applies the gate. Some missing evidence can currently raise before the summary is published. If the target report is absent after an earlier setup failure, the fallback can show skipped build and collection steps without identifying the failed setup stage.
- **Alternatives considered** — Relying on exception traces leaves the summary contract incomplete. Replacing the report format or adding a separate reporting service would add unnecessary integration work.
