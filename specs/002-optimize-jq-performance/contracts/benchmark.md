# Contract: jq Performance Commands and Reports

These are proposed interfaces to implement. The runtime command remains `recarve run <arm64-mach-o> [jq arguments...]`. Benchmark commands are repository maintenance tooling, invoked with Python 3.12 from the repository root. Arguments are passed directly as arrays to child processes. File paths containing spaces are supported.

## Manifest and fixture preparation

`python benchmarks/jq/generate_inputs.py --manifest <path> --output <directory>` generates deterministic inputs and verifies their declared hashes. A mismatch fails without silently changing the manifest. Fixed datasets are reused for all three roles. File-input paths may use a declared Windows host/guest path mapping; filter text and input contents remain identical.

## Calibrate

```text
python scripts/jq_benchmark.py calibrate
  --manifest <draft.json> --inputs <directory>
  --native <host-native-jq> --baseline <pre-change-recarve>
  --guest <jq-macos-arm64> --report <directory>
```

Collect native calibration and baseline-guest completion/correctness data for the draft sizes, recording all identities and limits. Draft sizing changes require rerunning affected calibration on all three hosts. Reports cannot count as acceptance measurements. Windows native portable cases prepend `--binary` through a declared platform argument list; guest jq keeps the Darwin argument list.

## Freeze

```text
python scripts/jq_benchmark.py freeze
  --manifest <draft.json>
  --calibration <linux-directory>
  --calibration <windows-directory>
  --calibration <intel-macos-directory>
  --output <manifest.json>
```

Require all categories/sizes/startup cases, consistent inputs and asset identities, baseline success and large native medians >=1 second. Emit an immutable manifest with verified input hashes and calibration references. Fail if the requested output already contains a different frozen manifest. Commit the manifest and generator before runtime optimization; changing it requires a new baseline and full recalibration.

## Collect

```text
python scripts/jq_benchmark.py collect
  --manifest <manifest.json> --inputs <directory>
  --native <host-native-jq> --baseline <pre-change-recarve>
  --candidate <optimized-recarve> --candidate-ref <full-candidate-commit-sha>
  --guest <jq-macos-arm64>
  --batch A|B --report <new-directory>
```

Require the frozen manifest, verified executable/build metadata, correct host architecture and an unused report directory. Initial and warm-up counts plus measured sample count come from the manifest. A and B are complete independent batches. Each batch runs all three roles sequentially on the same runner instance. Cycle all six permutations of native/baseline/candidate across rounds to distribute ordering bias.

The baseline source revision and lockfile hash must match the frozen manifest. Pass the candidate's full commit SHA with `--candidate-ref`. The collector checks that the candidate metadata names this commit and that its lockfile hash matches the committed `Cargo.lock` bytes from that commit. The candidate commit must exist in the collector's local Git object database. Baseline and candidate lockfile hashes may differ.

Timed boundaries start immediately before process creation and end after process completion and required file output closure. Windows includes suspended launch, job assignment and resume in elapsed time. No build/download, correctness hashing or fixture generation is included. The initial sample is a fresh process with recorded cache conditions; it is not claimed to have cold OS caches. Warm-ups also use fresh processes, so per-process engine startup remains measured.

File-backed stdin, stdout and stderr avoid output-collector backpressure. No interactive terminal is attached. Exact output capture and exit comparison apply to every sample. Do not normalize arbitrary whitespace or line endings. Windows `--binary` is an explicit manifest adaptation. Portable expected output comes from verified native jq; platform-specific expected output must have a pinned Apple Silicon reference matching the manifest.

POSIX adapters own launch/wait status, use exact-PID wait4 high-water marks and kill the process group on timeout. Windows adapters retain Job Object/process/thread handles through final query, restrict inherited handles to intended I/O, use correct Windows argument quoting and terminate the job on timeout. Every path closes handles and files and reaps the child. Metrics cannot be fabricated when an OS query fails.

Atomically persist `results.json` after each sample with setup state and all expected case IDs present. Save raw stdout/stderr and partial failures, then continue independent cases where possible. An instruction-limit error, timeout, invalid output or metric failure is explicit and does not count as a measured success. Keep the same frozen limits for baseline/candidate. No selective retry replaces a sample within an acceptance batch.

## Summarize

```text
python scripts/jq_benchmark.py summarize
  --manifest <manifest.json>
  --report <linux-A> --report <linux-B>
  --report <windows-A> --report <windows-B>
  --report <intel-macos-A> --report <intel-macos-B>
  --compatibility <evidence-index.json>
  --output <directory>
```

Emit `comparison.json` plus `summary.md`. Validate schema versions, unique identities, exactly two batches per host, full case/role/sample coverage, output comparisons, positive durations, memory metric compatibility and baseline/candidate compatibility evidence. Apply the model's formulas without rounding. Use display rounding only in Markdown. Include per-case results and explicit failed/inconclusive reasons before host and overall outcomes. Never treat absent reports as passing.

The compatibility index references baseline and candidate compatibility reports plus raw CLI outputs and immutable revision/guest/reference identities. The existing jq_compat report schema remains unchanged. The performance summarizer verifies that every baseline-passing group/case remains passing and that benchmark-specific references are correct. Existing report validation and comparison rules must be reused or matched rather than inferred from workflow job success alone.

## Exit codes

- 0 means command success; for summarize it means complete passing acceptance evidence.
- 1 means a correctness/performance gate or calibration condition failed.
- 2 means invalid arguments, schema, identities, missing evidence, unavailable setup, instability or another inconclusive condition.
- Interruptions preserve available partial artifacts and terminate owned children. Summarize returns nonzero for incomplete artifacts.

## CI interface

Proposed `.github/workflows/jq-performance.yml` supports `workflow_dispatch` and `workflow_call`, with immutable `baseline_ref`, `candidate_ref` and manifest identity inputs. The baseline revision is frozen before runtime changes. Validate refs and pass them as action inputs or structured process arguments, never interpolate untrusted values into shell code.

Calibration is a distinct operation before optimization and produces downloadable calibration evidence. Acceptance uses the frozen checked-in manifest. Matrix host/batch jobs use pinned labels and assert architecture. Every batch compares all three binaries locally, with matching executable identities across the two jobs for a host. Artifact names include host, batch and attempt. Use read-only repository permissions and upload partial evidence with always-run cleanup/report steps. A final always-run summary fails on missing host/batch artifacts. Existing compatibility workflows validate both immutable runtime revisions; their report artifacts feed the evidence index.

Runner budget is established during calibration, including predicted full sampling cost and compatibility overhead. A workflow timeout is inconclusive and preserves existing artifacts. Re-running acceptance creates an entirely new two-batch attempt for affected hosts and retains prior evidence. No automatic loop runs indefinitely or claims success by selecting favorable samples.

## Artifact schema

`results.json` contains `schema_version`, manifest/file identities, HostIdentity, ExecutableIdentity records, batch_id, fixed case inventory, sample_policy, setup/collection status, samples and compatibility references. `comparison.json` contains input report hashes, each CaseComparison, stability calculations, host/batch gates, all native proximity metrics, compatibility coverage and overall status/reasons. See [data-model.md](../data-model.md) for required fields and state transitions. Readers reject unsupported major schema versions and ignore only unknown optional fields.

## Initial workload definitions for calibration

A deterministic JSON Lines record contains an integer `value`, bounded integer array `values`, and ASCII `text` containing a fixed numeric suffix. Use fixed seeds and bounded record sizes so large total files can be streamed without building one large guest value. Small and large cases use the same filter and shape with fixed pre-calibrated record counts. Sorting arrays remain bounded independently of total record count. Parameters, exact serialized bytes and input sizes are written to the frozen manifest.

| Category | Proposed jq arguments/filter | Purpose |
| --- | --- | --- |
| Filtering | `-c 'select(.value % 2 == 0) | {value}'` | Selection and compact output |
| Aggregation | `-n 'reduce inputs as $r (0; . + $r.value)'` | Accumulate across bounded records |
| Sorting | `-c '.values | sort | .[0]'` | Repeated bounded sorts |
| Strings | `-r '.text | ascii_upcase | @base64'` | String transforms and output |
| Regular expressions | `-c '.text | capture("(?<suffix>[0-9]+)$")'` | Regex capture per record |
| Streaming | `--stream -n 'reduce inputs as $i (0; . + (if ($i | length) == 2 then 1 else 0 end))'` | Incremental leaf traversal |

The table describes argv items, with quoting shown for readability. Construct subprocess argument arrays directly. Represent at least one portable file-input case by supplying the data file to jq and using empty stdin; all roles receive equivalent file contents. Startup cases are `--version`, `-n '2 + 3'`, and `-c '.a'` with a tiny fixed object. Run calibration and correctness checks before adopting these cases. If any candidate filter exposes an existing unsupported behavior, choose a supported representative equivalent during calibration and document the change before freeze. After freeze, case substitution is prohibited.
