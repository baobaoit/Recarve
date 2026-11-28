# Recarve
A runtime for macOS ARM64 apps on x86_64.

Inspect the ARM64 slice of a thin or Universal Mach-O file:

```sh
cargo run -- inspect ./jq-macos-arm64
```

The report includes segment addresses and permissions, `LC_MAIN`, the dynamic
loader, linked libraries, and dynamic fixup metadata when present.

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
