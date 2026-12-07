# Recarve
A runtime for macOS ARM64 apps on x86_64.

Inspect the ARM64 slice of a thin or Universal Mach-O file:

```sh
cargo run -- inspect ./jq-macos-arm64
```

The report includes segment addresses and permissions, `LC_MAIN`, the dynamic
loader, linked libraries, and dynamic fixup metadata when present.
Add `--imports` after `inspect` to list imported symbols and their libraries.

Run a minimal ARM64 Mach-O executable with a self-contained `LC_MAIN` entry:

```sh
cargo run -- run ./exit42
```

Recarve maps the executable's segments at their preferred addresses and uses
the value returned by `LC_MAIN` as the process exit status. Arguments after the
executable are passed through `argc` and `argv`. The environment is empty.
The `libSystem` bridge supports `_read`, `getc` and `fread` on stdin. It
forwards `_write`, `fwrite`, `fputs`, and `fputc` to stdout or stderr
and supports `fflush` for output streams. Guest `FILE *` values are opaque
stream handles with queries through `fileno`, `feof`, and `ferror`.
The guest heap supports `malloc`, `calloc`, `realloc`, and `free` within a
64 MiB arena, with 16-byte-aligned allocations.
Memory bridges include `memcpy`, `memmove`, `memset`, `memcmp`, `bzero`,
`strlen`, and `__memcpy_chk`. They operate on guest memory and limit each
buffer or string scan to 64 MiB.
The Darwin `C` locale exposes `_DefaultRuneLocale` and `__maskrune`.
`setlocale` supports queries and selection of `C` with the empty guest
environment.
The runtime provides a per-execution stack guard, checks stack probes against
the guest stack mapping, and reports guest assertions or stack check failures
on stderr. Guest aborts produce exit status 134.
Guest `atexit` callbacks run in reverse registration order after a return from
`LC_MAIN` or a call to `exit`. Guest `_exit`, `_Exit`, and `abort` skip them.
The guest has one writable Darwin `errno` cell. Supported descriptor I/O,
stdio host errors, allocation failures, and invalid locale categories set
Darwin error numbers. Successful operations leave the cell unchanged.
Math bridges use Rust `libm` and the Darwin ARM64 floating-point ABI. The
math bridges do not emulate Darwin floating-point exception flags or update
guest `errno` for domain and range errors.
The workflow compares their results with native ARM64 fixtures for legacy
eager binds and `DYLD_CHAINED_PTR_64_OFFSET` binds and rebases. Legacy rebases,
weak and lazy binds, other chained pointer formats, Darwin syscalls, and
additional Darwin APIs remain outside this milestone.

## ARM64 execution probe

The `macOS ARM64 reference` workflow builds and calls a small ARM64 function
on Apple Silicon. Its Linux x86_64 job runs the same Mach-O object with
Recarve and compares the result with the native call.

On macOS with Xcode command-line tools, build the probe object with:

```sh
cat > /tmp/recarve-add42.s <<'ASM'
.text
.globl _add42
_add42:
    add x0, x0, #42
    ret
ASM
clang -arch arm64 -c /tmp/recarve-add42.s -o add42.o
```

On Linux x86_64 with Rust, a C compiler, CMake, and libclang, run:

```sh
cargo run -- add42.o 8
```

The output is `50`. This probe starts at the beginning of a relocatable
ARM64 Mach-O object's `__TEXT,__text` section. Use a leaf function that
takes one unsigned 64-bit argument and returns through the link register.
The workflow captures native results for `jq` as a separate reference for
future executable loading and linking work.

## Run the upstream ARM64 release of jq

Download `jq-macos-arm64` from the jq 1.8.1 release and run it with:

```sh
printf '[6,12,24]\n' | cargo run -- run ./jq-macos-arm64 add
```

The workflow compares the same upstream Mach-O on Apple Silicon and Linux
x86_64 for version reporting, basic JSON filters, raw output, null input, and a
compile error. Recarve reports an unsupported strong chained import when the
guest tries to access it. The runtime currently uses one guest thread and has
partial Darwin stdio, filesystem, and format-string support.

The **jq 1.8.1 compatibility matrix** workflow runs the nine upstream release
test groups on macOS ARM64 and through Recarve on Linux, Windows, and macOS Intel.
It also compares independent CLI cases byte for byte (stdout and stderr) and
checks their exit codes. Each job publishes a Summary table and artifacts with
the raw logs and JSON results. A matrix failure identifies a compatibility gap
or a failure before the test could run. Upstream shell drivers can stop within
a group after their first failing check.

## Access files from a macOS guest on Windows

Use relative guest paths from Recarve's working directory or drive-absolute
paths such as `C:/data/input.json`. Set `RECARVE_WINDOWS_ROOT` to an existing
local directory with an absolute drive-letter path to map guest paths such as
`/data/input.json` under that directory. With the setting unset, Recarve uses
the existing MSYS path conventions.

```powershell
$env:RECARVE_WINDOWS_ROOT = Join-Path (Get-Location).Path 'guest-files'
$data = Join-Path $env:RECARVE_WINDOWS_ROOT 'data'
New-Item -ItemType Directory -Force -Path $data | Out-Null
Set-Content -LiteralPath (Join-Path $data 'input.json') -Value '{"tag":"mapped"}' -Encoding ascii
cargo run --locked -- run ./jq-macos-arm64 -r '.tag' '/data/input.json'
```

The command prints `mapped`. Guest file operations support reading, writing,
seeking, querying metadata, creation, truncation, and appending. Guests can
also create directories, rename files, and unlink file entries. A mapped path
that leaves the configured root fails with Darwin `EACCES`. An invalid root
setting fails before the guest starts. See the [Windows guest resource
contract](specs/003-improve-windows-runtime/contracts/windows-resources.md).
