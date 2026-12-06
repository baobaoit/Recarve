# Quickstart: Validate the Windows runtime changes

Commands labeled planned require the feature's harness and fixtures. Use the [benchmark contract](contracts/windows-benchmark.md) for command arguments and the [resource contract](contracts/windows-resources.md) for guest behavior.

## Prepare the binaries and fixture inputs

Use Windows x86_64 with Git, Python 3.12, Rust 1.90.0, a C toolchain, CMake and libclang. Use Apple Silicon for native behavior captures and Linux x86_64 and Intel macOS for replay. Prepare and hash the jq 1.8.1 Windows x64 and macOS ARM64 release assets using the [existing jq asset definitions](../../benchmarks/jq/draft.json). Record the pinned compiler, flags and hashes for compiled ARM64 fixtures. Keep input generation, asset verification and builds outside timing.

From the repository root in PowerShell, build the pre-change control in a detached worktree.

```powershell
$baselineSha = '918be47e80a46d24c0d1414d5da8dbdeac58cc53'
$buildRoot = Join-Path (Get-Location) 'target/windows-runtime'
$assets = "$buildRoot/assets"
$guestJq = Join-Path $assets 'jq-macos-arm64'
git -c core.autocrlf=false worktree add --detach ../recarve-win-baseline $baselineSha
cargo +1.90.0 build --release --locked --manifest-path ../recarve-win-baseline/Cargo.toml --target-dir "$buildRoot/build-baseline"
$control = "$buildRoot/build-baseline/release/recarve.exe"
Get-FileHash $control -Algorithm SHA256
& $control inspect --imports $guestJq
```

Place [build identity metadata](data-model.md#runtime-process-samples-and-reports) next to the executable. Record the lockfile digest and resolved Unicorn vendor identity. Adjust the guest jq path to match the manifest's verified assets directory.

## Calibrate, freeze and capture the baseline

Dispatch the ARM64 reference workflow from the implementation ref with `capture_windows_fixtures=true`. Download its `windows-native-fixtures-*` artifact into `target/windows-runtime/assets` alongside the verified jq release binaries. The artifact includes compiler, import and disassembly evidence for the fixture builds. Generate deterministic jq inputs, capture native Windows jq references, and write the draft from those assets.

```powershell
$inputs = "$buildRoot/inputs"
python benchmarks/windows/prepare_suite.py inputs --inputs $inputs
$native = "$assets/jq-windows-amd64.exe"
python benchmarks/windows/capture_reference.py --id jq-version --kind native_windows_jq --host-id $env:COMPUTERNAME --assets $assets --binary $native --cwd $inputs --timeout 30 -- --binary --version
python benchmarks/windows/capture_reference.py --id jq-stdin --kind native_windows_jq --host-id $env:COMPUTERNAME --assets $assets --binary $native --cwd $inputs --stdin "$inputs/stdin.jsonl" --timeout 30 -- --binary -c .
python benchmarks/windows/capture_reference.py --id jq-file --kind native_windows_jq --host-id $env:COMPUTERNAME --assets $assets --binary $native --cwd $inputs --timeout 30 -- --binary -c . named.jsonl
python benchmarks/windows/prepare_suite.py draft --inputs $inputs --assets $assets --output benchmarks/windows/draft.json
```

Keep Apple Silicon reference captures and native jq provenance. Inspect representative runs for output equivalence, timer resolution, valid memory counters and runner feasibility.

Run the following planned commands in the same PowerShell session on Windows. Prepare the control executable before starting runtime changes. Collect and inspect both baseline batches before using the frozen suite to evaluate candidates.

```powershell
$suite = 'benchmarks/windows/manifest.json'
$inputs = "$buildRoot/inputs"
$assets = "$buildRoot/assets"
python scripts/windows_benchmark.py calibrate --manifest benchmarks/windows/draft.json --inputs $inputs --assets $assets --control $control --output "$buildRoot/calibration"
python scripts/windows_benchmark.py freeze --manifest benchmarks/windows/draft.json --calibration "$buildRoot/calibration" --output $suite
python scripts/windows_benchmark.py collect --manifest $suite --inputs $inputs --assets $assets --kind baseline --control $control --attempt baseline-1 --batch A --output "$buildRoot/baseline-1/A"
python scripts/windows_benchmark.py collect --manifest $suite --inputs $inputs --assets $assets --kind baseline --control $control --attempt baseline-1 --batch B --output "$buildRoot/baseline-1/B"
python scripts/windows_benchmark.py summarize --manifest $suite --batch-a "$buildRoot/baseline-1/A" --batch-b "$buildRoot/baseline-1/B" --output "$buildRoot/baseline-1/summary"
```

Expect every case to have correct bytes and exit status, first-invocation results, two sets of measured medians and a peak-memory value. Verify the jq startup difference and processing slowdowns against same-machine native jq. When calibration fails, retain that attempt, adjust the draft and use a new report directory. The versioned calibration report must account for every draft case and keep the raw captures used by freeze.

## Build a candidate

Substitute the full SHA of a committed candidate and record its build identity separately. For isolated trials use separate worktrees and build directories for the trial and its current control when that control differs from the original baseline.

```powershell
$candidateSha = 'FULL_CANDIDATE_COMMIT_SHA'
git -c core.autocrlf=false worktree add --detach ../recarve-win-candidate $candidateSha
cargo +1.90.0 build --release --locked --manifest-path ../recarve-win-candidate/Cargo.toml --target-dir "$buildRoot/build-candidate"
$candidate = "$buildRoot/build-candidate/release/recarve.exe"
Get-FileHash $candidate -Algorithm SHA256
```

## Replay a Windows mapped path workflow

On Windows, the following planned runtime scenario uses two different working locations with one equivalent set of bytes. Set `$guestJq` to the absolute location of the verified upstream ARM64 binary.

```powershell
$mappedRoot = Join-Path $buildRoot 'mapped'
$mappedFiles = Join-Path $mappedRoot 'recarve-example'
New-Item -ItemType Directory -Force -Path $mappedFiles | Out-Null
[System.IO.File]::WriteAllText((Join-Path $mappedFiles 'input.json'), '{"tag":"mapped"}')
$env:RECARVE_WINDOWS_ROOT = $mappedRoot
& $control run $guestJq -r '.tag' '/recarve-example/input.json'
& $candidate run $guestJq -r '.tag' '/recarve-example/input.json'
Remove-Item Env:RECARVE_WINDOWS_ROOT
```

Expect the recorded pre-change failure and candidate stdout `mapped` followed by LF, empty stderr and exit 0. Choose an unused guest path and ensure there is no corresponding baseline host file before the experiment. The smoke command is for inspection. For acceptance use the harness or workflow to capture raw bytes and compare with Apple Silicon running the equivalent file contents under its fixture path. Replay separate relative, drive-absolute and mapped cases with distinct contents, plus errno, offset and redirected I/O fixtures.

For mutation fixtures, reset an isolated test tree for each native and Windows run. Replay writing, creating, truncating, and appending to files, as well as directory creation, file rename, and file deletion. Compare resulting bytes, offsets, directory entries, and errors with the native reference. Include a denied change and a rename that encounters an existing destination. Verify Windows containment with cases for final and parent links and mixed path renames. Check that named-entry operations leave outside targets unchanged and that denied renames leave both entries unchanged. After jq passes on Windows, capture and replay the pinned additional application's success and expected failure.

## Collect each trial and evaluate the integrated candidate

Collect pinned-baseline bridge diagnostics and freeze the eligible target set before candidate timing. Use an uninstrumented release candidate for timing. For each isolated trial, run the two planned `collect` commands below with `--kind isolated`, a unique attempt ID and output path, and its current control and candidate. Run `summarize` for that attempt with `--trial ID` and an evidence file that records the trial and its target cases. Keep rejected, deferred and unstable results with their evidence.

Use the original baseline for the final integrated comparison. The planned `--evidence` file includes the frozen compatibility inventory, native-reference replays, frozen performance target set and trial results using the data model.

```powershell
python scripts/windows_benchmark.py collect --manifest $suite --inputs $inputs --assets $assets --kind integrated --control $control --candidate $candidate --attempt integrated-1 --batch A --output "$buildRoot/integrated-1/A"
python scripts/windows_benchmark.py collect --manifest $suite --inputs $inputs --assets $assets --kind integrated --control $control --candidate $candidate --attempt integrated-1 --batch B --output "$buildRoot/integrated-1/B"
python scripts/windows_benchmark.py summarize --manifest $suite --batch-a "$buildRoot/integrated-1/A" --batch-b "$buildRoot/integrated-1/B" --evidence "$buildRoot/evidence.json" --output "$buildRoot/integrated-1/summary"
```

Expect an all-case regression check, repeatable targeted elapsed-time improvement and separate computation timing and decision. On unstable data, start a new paired attempt and retain both old batches.

Use the existing [compatibility replay dispatcher](../../.github/workflows/jq-performance.yml), selecting the ref containing the workflow and fixture replay changes. It calls the [jq compatibility workflow](../../.github/workflows/jq-compatibility.yml) and [ARM64 reference workflow](../../.github/workflows/arm64-reference.yml) for each pinned runtime revision. The current dispatcher needs the planned additional fixture coverage before it can supply all feature 003 evidence.

```powershell
gh workflow run jq-performance.yml --ref WORKFLOW_REF -f mode=compatibility-replay -f baseline_ref=$baselineSha -f candidate_ref=$candidateSha -f reference_run_id=REFERENCE_RUN_ID -f reference_artifact=REFERENCE_ARTIFACT_NAME
```

Keep artifacts distinct by revision and attempt. Check native and all three host comparisons at the case level. The dispatcher can collect jq mismatches without failing the job, so inspect the reports to confirm every previously passing case still passes. Compare the reported rows with the frozen suite inventory so omitted cases are marked incomplete.

Run repository checks from the implementation checkout. The release test covers instruction-limit and callback behavior for execution changes.

```text
cargo fmt --all -- --check
cargo test --locked
cargo test --release --locked --test unicorn_instruction_count
python -m unittest discover -s scripts -p "test_*.py"
```
