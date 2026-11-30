# Quickstart: Validate macOS ARM64 jq

## Prerequisites

Use an x86_64 Windows, Linux, or Intel macOS host with Rust, a C toolchain, CMake, and libclang. Use Python 3.12 and Bash for the harness. On Windows the harness uses Git for Windows Bash and the runtime executable is `target/release/recarve.exe`.

Run the examples from the Recarve repository root in Bash. Use `python3` in place of `python` where needed.

## Build and run jq

```bash
cargo fmt --all -- --check
cargo test --locked
cargo build --release --locked
mkdir -p jq-release
curl -fL https://github.com/jqlang/jq/releases/download/jq-1.8.1/jq-macos-arm64 \
  -o jq-release/jq-macos-arm64
rec=target/release/recarve
# On Windows, use rec=target/release/recarve.exe
jq_bin=jq-release/jq-macos-arm64
"$rec" run "$jq_bin" --version
printf '[6,12,24]\n' | "$rec" run "$jq_bin" add
printf '[6,12,24]\n' > jq-release/input.json
"$rec" run "$jq_bin" add jq-release/input.json
```

Expect `jq-1.8.1` from the first command and `42` followed by a newline from each transformation. All three commands exit 0 with empty stderr.

```bash
"$rec" run "$jq_bin" recarve_missing_filter </dev/null > jq-release/compile.out 2> jq-release/compile.err
printf 'exit=%s\n' "$?"
"$rec" run jq-release/recarve-missing-binary > jq-release/launch.out 2> jq-release/launch.err
printf 'exit=%s\n' "$?"
```

Expect jq's compile diagnostic on stderr with exit 3, followed by a Recarve diagnostic identifying the missing file with a nonzero exit. Use the [CLI contract](contracts/cli.md) for the remaining diagnostic expectations.

## Compare a single host locally

Use a dedicated jq source checkout because `collect` writes a jq wrapper into that checkout.

```bash
git clone https://github.com/jqlang/jq.git jq-source
git -C jq-source checkout --detach 4467af7068b1bcd7f882defff6e7ea674c5357f4
```

Use the native artifact from a matrix run, extracted to `baseline/` so it contains `jq-release/jq-macos-arm64` and `native-report/results.json`. Alternatively, create those contents on Apple Silicon with the same pinned checkout and the downloaded release binary.

```bash
# On Apple Silicon, when creating the baseline locally:
mkdir -p baseline/jq-release
cp jq-release/jq-macos-arm64 baseline/jq-release/
chmod +x baseline/jq-release/jq-macos-arm64
python scripts/jq_compat.py collect --source jq-source \
  --binary baseline/jq-release/jq-macos-arm64 --report baseline/native-report
python scripts/jq_compat.py summarize --report baseline/native-report
```

```bash
# On x86_64, with the baseline available:
python scripts/jq_compat.py collect --source jq-source \
  --binary baseline/jq-release/jq-macos-arm64 --recarve "$rec" --report target-report
python scripts/jq_compat.py summarize --report target-report --baseline baseline/native-report
```

A passing summary shows all 24 entries passing or matching on that host. The [verification contract](contracts/verification.md) describes the comparison rules.

## Verify the milestone in CI

In GitHub Actions, manually run **Recarve milestone validation** for the implementation ref. It runs Rust formatting, locked Cargo tests, workflow lint, the Python harness tests, the ARM64 reference and Linux replay, and the jq compatibility matrix at the same commit. [Milestone workflow](../../.github/workflows/milestone-validation.yml)

Confirm the reference capture and Linux replay pass. Check the matrix for 24 passing native entries and 24 matching entries on each of Windows, Linux, and Intel macOS. Record the run URL and commit. For failures, use the job summary and artifacts to identify the failed stage or first differing case. Use that evidence to guide runtime fixes, then rerun validation for the updated commit.
