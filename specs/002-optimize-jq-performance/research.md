# Research: Optimize jq Performance

## Evidence and boundaries

Reviewed the Cargo manifests, execution and bridge symbols, benchmark tools, workflows, and recorded calibration and rolling results. The Git checkout is `test` and the Spec Kit feature identifier is `002-optimize-jq-performance`.

## 1. Keep the current execution engine and optimize measured host overhead

**Decision**: Retain Rust 2024, the locked `unicorn-engine` 2.1.5 dependency with AArch64 support, and the existing run command. Establish release baselines and separate diagnostic profiling before modifying hot paths.

**Rationale**: The existing Darwin compatibility behavior provides a useful correctness baseline. Changing the engine would expand this feature beyond evidence-based optimization. `executable::call_guest` uses a finite instruction count and surfaces bridge errors and termination explicitly. Retain these semantics and the configured limits in comparisons.

**Alternatives considered**: Engine replacement, substituting native jq, bypassing guest execution, disabling instruction counting, and broad global instruction hooks. These either expand scope, violate execution requirements, or change the comparison conditions. Ordinary native profiling or optional coarse host-side counters are diagnostic tools only. Instrumented runs never supply acceptance timing.

## 2. Candidate changes, ranked after profiling

**Decision**: Investigate the following within existing modules, retaining only changes supported by profiles and paired measurements.

| Area | Current source evidence | Initial design | Required invariants |
| --- | --- | --- | --- |
| Heap | `Heap::find_space` scans live allocations from the arena start | Address-ordered free spans with splitting and adjacent-span coalescing, if allocation scans dominate | 64 MiB arena, 16-byte alignment, zero-size conventions, errno, successful ownership transfer only, failed realloc retains old data and pointer |
| Guest memory | `validate_buffer` obtains a fresh region vector, byte operations repeat it, and string reads scan then reread | One mapping snapshot per operation and bounded chunks; avoid persistent cross-operation caches initially | Check every touched byte's permissions, overflow and range limits, early NUL and mismatch termination, overlapping moves, lazy mappings |
| Bridges | `install_bridge_dispatch` uses a tree lookup and clones an Arc callback | Bounds-checked slot table of copyable bridge descriptors, including a descriptor for math functions | Narrow hook range, invalid slot handling, guest callback PC/LR changes, nested qsort, termination and errors |
| I/O | Transfer and stream helpers allocate temporary buffers and lock/flush frequently | Reuse bounded scratch buffers and reduce copies within the existing synchronous behavior | Partial reads/writes, error timing, errno, descriptor closure, stream order and existing flush semantics |

**Rationale**: These candidates reduce repeated host work without requiring new guest features. Each optimization remains independently reviewable. Begin with safe Unicorn memory APIs and owned Rust buffers. Keep code and guest behavior in their existing modules.

**Alternatives considered**: Bump-only allocation loses reuse; persistent mapping caches risk stale permissions; unchecked guest pointers introduce unnecessary unsafe behavior; deferred output buffering changes flush/error semantics. Release-profile tuning is a secondary measured experiment, with compiler, flags and profiles recorded for both builds.

## 3. Dedicated performance harness with existing compatibility coverage

**Decision**: Add a Python 3.12 performance harness and versioned JSON contracts alongside `scripts/jq_compat.py`, keeping the compatibility harness's public commands and report format intact. Reuse its environment/path conventions and atomic report-writing pattern where appropriate.

**Rationale**: Existing compatibility reports round timings to hundredths of a second, collect one invocation per case, and compare against Darwin ARM64 for correctness. They cannot supply paired host-native performance acceptance. New timings use integer `perf_counter_ns` deltas and fresh processes with file-backed input/output. Process spawn, input reading, output writing and wait completion are timed. Output comparison and hashing happen after timing. No shell or jq wrapper is inserted into timed commands.

**Alternatives considered**: Timing whole upstream shell suites combines many processes and shell overhead; reusing rounded timing fields loses resolution; piping all output through a Python collector can measure the collector. Retain upstream suites as correctness gates and measure fixed direct invocations separately.

## 4. Pin assets and calibrate before freeze

**Decision**: Use jq 1.8.1 release assets `jq-macos-arm64`, `jq-linux-amd64`, `jq-windows-amd64.exe`, and `jq-macos-amd64`. Pin SHA-256 for every asset using upstream release checksums. Record the existing guest SHA-256 and jq source commit from the compatibility harness. Verify downloads before execution.

**Rationale**: A host-native jq of a different version or build could distort results. Native Windows invocations use jq's `--binary` option for portable stdout comparison so Windows text newline conversion does not invalidate comparisons. Record this explicit host adaptation. Any unavoidable platform-specific case needs a declared Apple Silicon expected result before manifest freeze.

**Alternatives considered**: System package-manager jq may change version; using ARM64 native timings on another machine is not a host-native performance comparison.

**Decision**: Calibrate deterministic small and large cases on all three x86_64 hosts using host-native jq and the pinned pre-change runtime. Freeze the manifest and generated-input hashes before running qualifying optimization measurements. Include three startup cases plus small and large cases for all six processing categories. The larger case in each category must take at least one second natively on every reference host, while the pre-change guest stays within its existing memory bounds and case instruction/time limits.

**Rationale**: A 64 MiB guest arena constrains how much data a guest can process at once. Use bounded records/arrays and deterministic repeated work or streamed records. Verify pre-change completion and select final sizes from all host evidence before committing one manifest. Record a feasibility failure if the full workload set cannot meet the duration and runner-budget requirements.

**Alternatives considered**: Per-run adaptive sizing prevents direct before/after comparisons; selecting only accelerated cases after optimization biases the result.

## 5. Paired timing, stability and acceptance

**Decision**: Build baseline and candidate with the same pinned Rust toolchain and C toolchain environment, separate target directories and their own committed lockfiles. Freeze the baseline runtime SHA immediately before implementation work. Pin runner labels `ubuntu-24.04`, `windows-2025`, and `macos-15-intel`; assert x86_64/AMD64 and record image version, processor and workflow IDs.

**Rationale**: Labels do not freeze virtual-machine hardware or image contents, so each complete comparison runs on one runner instance. Use two independent batch jobs per host, each with the native, baseline and candidate executables. Each case gets an initial sample, three warm-ups, and at least ten measured fresh processes for each executable. Cycle all six executable-order permutations across rounds. Jobs sharing a host never run benchmark processes concurrently.

**Decision**: Compute stability for each executable/case as `max(batch_median_1, batch_median_2) / min(batch_median_1, batch_median_2) - 1 <= 0.10`. Retain every measured sample and compare batches with matching manifest, executable and environment identities. Unstable, mismatched or incomplete evidence is inconclusive and cannot pass. Re-runs produce new paired batch sets and preserve prior reports; never drop selected samples or combine a favorable old batch with a new one.

**Rationale**: Acceptance requires a 2x geometric mean processing speedup on each host in both batches, no case slower by more than 10%, and no larger-case memory increase above 20%. Native proximity is reported independently as an aspirational result. Median uses the mean of the central pair for an even count; p95 uses nearest-rank `ceil(0.95*n)`. Compute geometric means in log space, weighting each fixed processing case equally, and compare unrounded values.

**Alternatives considered**: One shared CI run cannot prove stability; cross-host ratios and pooled host averages can conceal a platform regression; excluding timeouts biases aggregates.

## 6. Exact child peak memory instead of polling

**Decision**: Collect a process-specific kernel high-water mark for larger cases. POSIX launch/wait ownership uses `wait4(pid, ...)` exactly once and returns `ru_maxrss`; convert Linux KiB to bytes and preserve macOS bytes. Keep timeout checks and process-group termination under that same collector's ownership. Do not mix Popen's reaping with wait4 or use cumulative `RUSAGE_CHILDREN`.

**Decision**: Windows uses a minimal ctypes adapter with explicit signatures, owned process/thread/job handles and cleanup. Create a suspended child with redirected handles, assign it to a fresh Job Object, resume it, wait for completion and query `PeakProcessMemoryUsed` before closing the job. Set kill-on-job-close for cleanup. Record this as peak committed process memory in bytes, not resident memory. Assignment/query failures make the sample invalid.

**Rationale**: Polling misses short peaks. Per-child counters avoid historical peaks from unrelated runs. Windows commit and Unix resident peaks are compared only within the same host and metric, never against one another. For each larger case, the peak-memory acceptance ratio uses the maximum measured candidate peak divided by the maximum measured baseline peak in that batch.

**Alternatives considered**: psutil polling is approximate; querying Windows counters after the process exits may lose information; a Rust measurement executable adds a second packaging/build interface. The small platform adapters are isolated and require focused lifecycle tests.

## 7. Vendored Unicorn follow-up

**Decision**: Keep `0daeb898a38c337f36b4de09dc3bedb427ad3c4b` as the registry-based baseline. Use `c25435d42a776e939d64d562baae0dd337332914` as the first vendored candidate to validate. Cargo's path patch selects the checked-in Unicorn 2.1.5 source, which counts instructions directly in translated ARM64 code when the built-in count hook can run alone. At callback addresses, the existing hook path handles callbacks. The fast path also falls back on stop requests or when the count limit is reached. The source and patch are recorded in [vendor/README.md](../../vendor/README.md).

**Rationale**: The pinned baseline's 600,000-record aggregate profile attributed about 34.75% of sampled CPU time to `helper_uc_tracecode` and 14.62% to `helper_check_exit_request_aarch64`. The recorded comparison of ordinary locked builds measured one complete aggregate per role per host and found about 1.71× speedup on Linux, 1.75× on Windows and 1.93× on Intel macOS, with matching outputs and exits. Intel macOS peak RSS was about 25.5% higher. Repeat that memory measurement with the frozen workload set. See [T017 evidence](tasks.md#phase-3-user-story-1---process-json-closer-to-native-speed-priority-p1).

**Validation**: Reuse the behavioral cases in [the C probe](../../benchmarks/jq/experiments/check-unicorn-count.c) through the Rust binding so ordinary locked builds exercise the dependency on all three hosts. The probe already specifies short exact counts with and without a bounded hook, repeated starts, zero count followed by a bounded run, and a hook that stops before executing the instruction. Compare runtime callback behavior with the existing Apple Silicon fixtures and retain baseline and candidate jq compatibility reports.

Record dependency provenance from the package selected by locked `cargo metadata`: the baseline metadata carries the registry checksum from its committed lockfile, while candidate metadata carries `vendor/unicorn-engine-sys-2.1.5` and that directory's Git tree ID from the candidate commit. The frozen draft pins the baseline provenance; acceptance rejects metadata that omits or changes the role's Unicorn source.

**Build evidence**: The full commit identifies the vendored source. A Cargo resolution check and the committed vendor tree ID make the chosen source explicit in metadata. The current vendored tree is `b92ad70316f5e59cc1047cde4c1a98a78ef93510` at `c25435d`. Keep build metadata tied to the exact measured executable and each role's committed lockfile. Commit `4f1e236` already checks candidate lockfile bytes directly from Git using `--candidate-ref`. See [the build identity contract](contracts/benchmark.md#build-identity).

**Alternatives considered**: The shorter trace-helper callback path produced a smaller improvement in the recorded local aggregate pairs. The free-span heap experiment provided about 0.10% difference in a single Linux aggregate pair, so revisit it only if profiles of a relevant frozen case justify it. The rolling workflow's patch overrides are useful for diagnostics. The candidate for acceptance comes from a normal locked build of an immutable commit with its checked-in dependency configuration.

**Calibration decision**: The original calibration failed the native duration and guest instruction-limit checks. The 350,000-record filter probe timed out on Windows and projected roughly 9,941 seconds on Linux and 10,477 seconds on Intel macOS per batch for that case alone, with the original baseline standing in for the candidate. Use these measurements to prioritize feasibility checks. The draft parameters for freeze must be supported by passing native and original-baseline calibration on all three platforms. See [T015 evidence](tasks.md#phase-2-foundational-blocking-prerequisites).

## Sources

- [Unicorn 2.1.5 Rust API](https://docs.rs/unicorn-engine/2.1.5/unicorn_engine/struct.Unicorn.html)
- [Cargo release profiles](https://doc.rust-lang.org/cargo/reference/profiles.html)
- [Python timing clocks](https://docs.python.org/3/library/time.html#time.perf_counter_ns)
- [Python wait4](https://docs.python.org/3/library/os.html#os.wait4)
- [jq 1.8.1 release assets](https://github.com/jqlang/jq/releases/tag/jq-1.8.1)
- [jq manual](https://jqlang.org/manual/)
- [GitHub hosted runners](https://docs.github.com/en/actions/reference/runners/github-hosted-runners)
- [Windows Job Object extended limit information](https://learn.microsoft.com/en-us/windows/win32/api/winnt/ns-winnt-jobobject_extended_limit_information)
- [Apple XNU child resource accounting](https://github.com/apple-oss-distributions/xnu/blob/main/bsd/kern/kern_resource.c)
- [Windows process creation flags](https://learn.microsoft.com/en-us/windows/win32/procthread/process-creation-flags)
- [Windows job assignment](https://learn.microsoft.com/en-us/windows/win32/api/jobapi2/nf-jobapi2-assignprocesstojobobject)
- [Windows CreateProcess](https://learn.microsoft.com/en-us/windows/win32/api/processthreadsapi/nf-processthreadsapi-createprocessw)

## Resolution

The baseline revision, candidate starting point and build identity design are established above. Full-category profiles, passing calibration, frozen case sizes, and stable acceptance results remain evidence to collect during implementation.

## Verified jq 1.8.1 asset identities

| Role | Asset | SHA-256 |
| --- | --- | --- |
| Guest | jq-macos-arm64 | a9fe3ea2f86dfc72f6728417521ec9067b343277152b114f4e98d8cb0e263603 |
| Linux native | jq-linux-amd64 | 020468de7539ce70ef1bceaf7cde2e8c4f2ca6c3afb84642aabc5c97d9fc2a0d |
| Windows native | jq-windows-amd64.exe | 23cb60a1354eed6bcc8d9b9735e8c7b388cd1fdcb75726b93bc299ef22dd9334 |
| Intel macOS native | jq-macos-amd64 | e80dbe0d2a2597e3c11c404f03337b981d74b4a8504b70586c354b7697a7c27f |

Research verified release asset digests through the upstream release API. Implement download verification against these pinned identities before launching executables. jq source reference remains `4467af7068b1bcd7f882defff6e7ea674c5357f4`.
