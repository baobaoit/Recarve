# Workflow Verification Contract

## Focused native reference

[arm64-reference.yml](../../../.github/workflows/arm64-reference.yml) captures the pinned native executable, its Mach-O identity and metadata, representative jq outcomes, and focused fixture results as `macos-arm64-reference`. Linux x86_64 consumes that artifact and compares the selected checks with the captured results. Job summaries and available artifacts provide evidence for diagnosis.

## Compatibility matrix

[jq-compatibility.yml](../../../.github/workflows/jq-compatibility.yml) collects its own native Apple Silicon baseline. Its `jq-macos-arm64-baseline` artifact supplies the pinned executable and native report to the Windows x86_64, Linux x86_64, and Intel macOS jobs. All four jobs use source revision `4467af7068b1bcd7f882defff6e7ea674c5357f4` and executable SHA-256 `a9fe3ea2f86dfc72f6728417521ec9067b343277152b114f4e98d8cb0e263603`.

- The [harness](../../../scripts/jq_compat.py) defines the nine upstream groups and 15 independent case inputs. Each suite group must complete with exit status 0 within 180 seconds. Group logs support diagnosis.
- Each independent case must complete within 60 seconds. Compare each stream by bytes and each exit status by value. The native baseline requires the expected status for every case, including 3 for the compile error and 7 for the explicit error exit.
- `collect` captures the observations. `summarize` applies the compatibility gate and returns nonzero for a failed comparison. A missing or invalid baseline, setup failure, timeout, missing comparison evidence, or mismatch fails the gate.
- Publish a job summary identifying the host and failed setup stage or affected cases. Retain available raw logs and result files for diagnosis. A missing log required for an independent comparison fails that comparison even if the recorded exit code matches.

See the [data model](../data-model.md) for report fields.
