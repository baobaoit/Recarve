# Data Model: jq Performance Evidence

All serialized artifacts use UTF-8 JSON with `schema_version: 1`. Durations are positive integer nanoseconds; byte counts are nonnegative integers. Identities use SHA-256 of exact bytes. Timestamps are UTC. Unknown required measurements are explicit errors, never zeros. Relative artifact paths must remain inside their report directory.

## WorkloadManifest

Fields: schema_version, manifest_id, jq_version, generator_revision, generator_sha256, asset records, toolchain selection, environment allowlist, sample policy, workload cases, baseline runtime identity and calibration evidence references. The baseline runtime identity includes its full revision, exact `Cargo.lock` hash, release build settings and `unicorn_source` provenance. `manifest_id` is SHA-256 of canonical JSON excluding the manifest_id field (sorted keys, compact separators, UTF-8, no insignificant whitespace). Each report also records the exact manifest file hash.

States: draft -> calibrated -> frozen. Calibration fixes input bytes, parameters, jq arguments, case IDs, expected-reference policy, limits and timeouts. Editing any frozen field creates a new manifest identity and invalidates previous acceptance evidence. Formal candidate measurements use the frozen manifest. Calibration uses host-native jq and the original baseline only.

## BenchmarkCase

Fields: unique case_id, category (startup/filter/aggregate/sort/string/regex/stream), size_class (startup/small/large), jq_args, optional native_windows_args, deterministic generator parameters, input relative path, input_sha256, input_bytes, input_mode (stdin/file), output_mode (regular file), expected exit status, reference_kind (portable/Apple-Silicon), reference hashes if applicable, instruction_limit, timeout_seconds and calibration duration per host.

Relationships: belongs to one manifest; has samples for every executable and batch. Fixed coverage is three startup cases (version, null constant, tiny filter) and small/large cases in all six processing categories. Input generator uses seeded deterministic output, bounded records and no clock/random environment dependence. stdin and file input are both represented. Large native calibration median >=1 second per host. Workload-specific counts remain identical across hosts after freeze.

## ExecutableIdentity

Fields: role (native/baseline/candidate), executable_sha256, asset/revision identifier, version output, jq guest hash for Recarve roles, full source SHA, lockfile hash, Rust/C compiler versions, build profile and flags, target triple and distributable filename. All batches for a host use identical executable identities. Baseline revision is recorded before runtime optimization and never advanced to improve acceptance results.

For new acceptance evidence, both Recarve roles carry a required `unicorn_source` object from the corresponding build metadata. Native jq omits this field. Historical version 1 calibration and diagnostic records may omit it. An acceptance reader reports missing provenance as inconclusive.

| Field in `unicorn_source` | Type | Requirement |
| --- | --- | --- |
| `kind` | string | Required. `registry` for the original baseline and `vendored` for the checked-in candidate. |
| `version` | string | Required. Resolved `unicorn-engine-sys` version, currently `2.1.5` for both. |
| `registry_checksum` | string | Required for `registry`. Lowercase 64-hex SHA-256 from that revision's committed lockfile entry. Omit for `vendored`. |
| `vendor_path` | string | Required for `vendored`. Repository-relative path using forward slashes. Currently `vendor/unicorn-engine-sys-2.1.5`. Omit for `registry`. |
| `vendor_tree_oid` | string | Required for `vendored`. Full lowercase 40-hex Git tree ID for `vendor_path` at the recorded runtime commit. Omit for `registry`. |

The executable, source SHA, lockfile digest and dependency identity refer to the same build. The baseline lockfile matches the frozen manifest. The candidate lockfile digest comes from its own committed Git blob. Compare each role's full executable identity across batches on the same host.

## BuildMetadata

`metadata.json` lives beside each Recarve executable. Its required build fields for new acceptance evidence are:

| Field | Type | Meaning |
| --- | --- | --- |
| `source_sha` | string | Full lowercase 40-hex commit SHA for the checkout used to build this executable. |
| `binary_sha256`, `lockfile_sha256` | string each | Lowercase 64-hex SHA-256 digests of the executable and that commit's exact `Cargo.lock` bytes. |
| `rustc_version`, `c_compiler_version`, `target_triple`, `host` | string each | Compiler versions, build target triple, and host key (`linux`, `windows`, or `intel-macos`). |
| `build_command` | array of strings | Cargo command and release/lock options used for the build. |
| `unicorn_source` | object | Dependency provenance as defined under [ExecutableIdentity](#executableidentity). |

Derive `unicorn_source` from the package selected by locked `cargo metadata`, then verify it against that role's lockfile or committed vendor tree. Historical calibration and diagnostic records may omit this field; new acceptance records may not.

Map `source_sha` to `full_source_sha`, `binary_sha256` to `executable_sha256`, and `build_command` to `build_profile_and_flags` when forming the executable identity. Preserve the lockfile digest and Unicorn source object. Other existing diagnostic build fields may be carried as optional metadata.

## HostIdentity

Fields: platform, architecture, runner_label, runner_image_version, CPU model, logical CPU count, OS version, workflow_run_id, job_id, runner_instance_id and measurement environment. Architecture must be x86_64 or AMD64. A batch's three executable roles share one host instance. Two batches on different instances require matching platform, image, CPU model, toolchain and environment identities; otherwise comparison is inconclusive.

## Sample

Fields: sample_id, case_id, role, batch_id, phase (initial/warmup/measured), round_index, execution_order, started_at, duration_ns, exit_status, stdout/stderr artifact paths and hashes, correctness status, optional peak_memory_bytes, memory_metric, raw_memory_value and conversion rule, execution status and error details.

New collector reports include `cache_conditions` for each sample. It records `process` as `fresh_process`, `filesystem_cache` as `uncontrolled_shared_os_cache`, `cache_flush` as false, and a human-readable `description`. Warm-up and measured descriptions note that prior processes may have warmed shared caches. Older reports may omit this field.

States: pending -> running -> completed/timeout/launch_error/measurement_error/interrupted. A completed process can still fail correctness. No terminal failure can be reclassified as a valid timing sample. Partial records are atomically saved. Every measured sample must match the case reference. Large measured samples require a valid peak-memory value. Warm-ups and initial samples do not enter acceptance aggregates.

## MeasurementBatch

Fields: schema_version, report_id, batch_id (A/B), manifest identities, host identity, executable identities, calibration references, sample policy, cases/samples, setup failures, compatibility evidence references and collection status. Exactly one initial sample, at least three warm-ups and at least ten measured samples per case/role are required. Fix the measured count before collection. Duplicate sample IDs, missing rounds and unknown case IDs invalidate acceptance. Resume is a new attempt, not an append to a partially collected acceptance batch.

## CaseComparison and AcceptanceReport

Derived values per case/role/batch: median_ns, p95_ns, maximum measured peak bytes, correctness, per-case speedup, candidate/native slowdown and candidate/baseline time and memory ratios. Each host/batch has equally weighted processing geometric means; startup cases are separate. Keep raw unrounded values for gates.

Acceptance status is passed, failed or inconclusive. Failed covers valid evidence missing a speed, correctness or resource gate. Inconclusive covers missing evidence, environment/identity mismatch, timeout, unstable batches or measurement failure. A failed known case remains visible even if the overall evidence is also incomplete. Every non-passed status prevents acceptance.

Relationships: exactly two compatible batches per host, all three required hosts, one fixed manifest. Compatibility evidence covers the pinned baseline and candidate revisions against the same Apple Silicon reference. All baseline-passing groups and independent cases must remain passing. Existing failing groups remain visible as existing gaps; benchmark correctness must always pass.

## Validation and calculations

- Per-case speedup = baseline median / candidate median. Required processing geometric mean >=2.0 on each host in each batch.
- Native slowdown = candidate median / native median. Report mean, worst case and startup added milliseconds as longer-term goal progress.
- Time regression = candidate median / baseline median <=1.10 for every fixed case, including startup.
- Memory ratio = maximum candidate measured peak / maximum baseline measured peak <=1.20 for each large case in each batch. Require matching memory metric kinds.
- Median of an even sample count averages its two middle values. p95 is sorted sample at one-based rank ceil(0.95*n).
- Stability = max(median_A, median_B) / min(median_A, median_B) - 1 <=0.10 for each role/case. Nonpositive/invalid denominators invalidate evidence.
- Geometric means use exp(mean(log(ratio))) with equal case weighting and no rounding before gate evaluation. A failing or missing case never disappears from the denominator to obtain a passing aggregate.
- Linux memory metric is peak resident bytes (ru_maxrss * 1024); macOS is peak resident bytes (ru_maxrss); Windows is peak committed process bytes (Job Object PeakProcessMemoryUsed). Only same-host, same-kind ratios are meaningful.
