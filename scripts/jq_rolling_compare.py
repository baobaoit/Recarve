"""Measure one complete aggregate per role for the rolling three-host workflow."""
import hashlib
import json
import os
from pathlib import Path
import platform
import sys
import urllib.request

ROOT = Path.cwd()
CANDIDATE = ROOT / 'candidate'
sys.path[:0] = [str(CANDIDATE / 'scripts'), str(CANDIDATE / 'benchmarks/jq')]
from benchmark_process import run_posix, run_windows
from generate_inputs import build_input

out = ROOT / 'evidence'
out.mkdir(exist_ok=True)
draft = json.loads((CANDIDATE / 'benchmarks/jq/draft.json').read_text())
case = next(c for c in draft['workload_cases'] if c['case_id'] == 'aggregate-large')
case['generator']['record_count'] = 600000
data = build_input(case)
assert hashlib.sha256(data).hexdigest() == 'e52134011e4cb14608a5326c0fcb7b22e99bba906f74873ad65ef41d1e394b12'
fixture = ROOT / 'aggregate.jsonl'
fixture.write_bytes(data)
del data
assets = {}
for key in (os.environ['NATIVE_KEY'], 'guest'):
    asset = draft['asset_records'][key]
    dest = ROOT / asset['filename']
    url = f"https://github.com/jqlang/jq/releases/download/jq-1.8.1/{dest.name}?run={os.environ['GITHUB_RUN_ID']}-{os.environ['GITHUB_RUN_ATTEMPT']}"
    urllib.request.urlretrieve(url, dest)
    if hashlib.sha256(dest.read_bytes()).hexdigest() != asset['sha256']:
        raise ValueError(f'Invalid sha256 for {key}')
    if os.name != 'nt':
        dest.chmod(0o755)
    assets[key] = str(dest)
suffix = '.exe' if os.name == 'nt' else ''
native = [assets[os.environ['NATIVE_KEY']]]
if os.name == 'nt':
    native.append('--binary')
roles = [
    ('native', native),
    ('baseline', [str(ROOT / f'baseline/target/release/recarve{suffix}'), 'run', assets['guest']]),
    ('candidate', [str(CANDIDATE / f'target/release/recarve{suffix}'), 'run', assets['guest']]),
]
env = dict(os.environ, LC_ALL='C', TZ='UTC', RECARVE_INSTRUCTION_LIMIT='100000000000')
expected = (str(sum(range(600000))) + '\n').encode()
runner = run_windows if os.name == 'nt' else run_posix
rows = []
for role, command in roles:
    stdout, stderr = out / f'{role}.stdout', out / f'{role}.stderr'
    sample = runner(command + case['jq_args'], cwd=ROOT, env=env, stdin_path=fixture,
                    stdout_path=stdout, stderr_path=stderr, timeout_seconds=900)
    ok = (sample.status == 'completed' and sample.exit_status == 0 and sample.error is None
          and stdout.read_bytes() == expected and stderr.read_bytes() == b'')
    row = dict(role=role, status=sample.status, exit_status=sample.exit_status,
               seconds=sample.duration_ns / 1e9 if sample.duration_ns else None,
               peak_bytes=sample.peak_memory_bytes, correct=ok)
    rows.append(row)
    report = dict(host=os.environ['HOST_KEY'], platform=platform.platform(),
                  revision=os.environ['GITHUB_SHA'], baseline=draft['baseline_runtime']['revision'],
                  input_sha256='e52134011e4cb14608a5326c0fcb7b22e99bba906f74873ad65ef41d1e394b12',
                  memory_metric='peak commit' if os.name == 'nt' else 'peak RSS', results=rows)
    (out / 'report.json').write_text(json.dumps(report, indent=2) + '\n', encoding='utf-8')
    with open(os.environ['GITHUB_STEP_SUMMARY'], 'a', encoding='utf-8') as summary:
        summary.write(f"- {os.environ['HOST_KEY']}: `{json.dumps(row)}`\n")
if not all(row['correct'] for row in rows):
    sys.exit(1)
