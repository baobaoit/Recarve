# CLI Contract

```text
recarve run <arm64-mach-o-executable> [arguments...]
```

- The milestone executable is the original upstream macOS ARM64 jq 1.8.1 release. The host runtime runs on x86_64 Windows, Linux, and Intel macOS.
- The executable operand becomes guest `argv[0]`. Arguments after it become guest arguments in order, including switches such as `--version`.
- Guest standard input comes from the caller. Standard output and standard error remain separate byte streams for redirected commands and pipelines.
- The guest reads supported file inputs from the caller's working directory when given relative paths. The contract covers jq input files, filter files, and file-loading options used in the suite.
- A completed guest command returns its guest exit status. A guest diagnostic, such as jq's compile error, stays on its original stream. A launch or execution failure returns a nonzero status with a Recarve diagnostic on standard error that identifies the cause.
- The existing `inspect` command and relocatable object probe remain supported entry points for reference checks.

See the [quickstart](../quickstart.md) for example invocations and the [verification contract](verification.md) for parity rules.
