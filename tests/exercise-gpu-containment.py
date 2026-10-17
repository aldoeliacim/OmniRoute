"""Controlled live fault-containment exercise; run as root after test activation.

Denies GPU access to Jellyfin's cgroup, not to the host/other GPU consumers.
Replays a clearly labelled fault through the actual sandboxed monitor, checks
native software HLS, and restores only the two acceleration settings and the
runtime policy created by this test. Never wedges/resets the real GPU.
"""
import argparse
from contextlib import closing
from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
import shlex
import sqlite3
import subprocess
import time
import urllib.request

parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument('--selected', required=True, type=Path)
parser.add_argument('--output', required=True, type=Path)
args = parser.parse_args()
ROOT = Path(__file__).resolve().parents[1]
OUTPUT = args.output
OUTPUT.mkdir(parents=True, exist_ok=True)
OUTPUT.chmod(0o700)
with closing(sqlite3.connect('file:/var/lib/jellyfin/data/jellyfin.db?mode=ro', uri=True)) as database:
    token = database.execute('select AccessToken from ApiKeys limit 1').fetchone()[0]


def run(*args):
    result = subprocess.run(list(args), text=True, capture_output=True, timeout=180)
    if result.stdout:
        print(result.stdout.strip(), flush=True)
    if result.returncode:
        raise RuntimeError(f'{args[0]} failed: {result.stderr[-2000:]}')
    return result.stdout.strip()


def quiet(*args):
    return subprocess.check_output(args, text=True).strip()


def api(path='/System/Configuration/encoding', data=None):
    request = urllib.request.Request('http://127.0.0.1:8096' + path,
        data=None if data is None else json.dumps(data).encode(),
        headers={'X-Emby-Token': token, 'Content-Type': 'application/json'},
        method='GET' if data is None else 'POST')
    with urllib.request.urlopen(request, timeout=10) as response:
        body = response.read()
    return json.loads(body) if body else {}


current = api()
original = {key: current[key] for key in ('HardwareAccelerationType', 'EnableHardwareEncoding')}
assert original == {'HardwareAccelerationType': 'qsv', 'EnableHardwareEncoding': True}
assert not any(session.get('TranscodingInfo') for session in api('/Sessions')), 'a user is transcoding; do not disturb them'
pid_before = quiet('systemctl', 'show', 'jellyfin', '--value', '-p', 'MainPID')
boot_before = Path('/proc/sys/kernel/random/boot_id').read_text()
assert quiet('systemctl', 'show', 'jellyfin', '--value', '-p', 'DevicePolicy') == 'auto'
assert not quiet('systemctl', 'show', 'jellyfin', '--value', '-p', 'DeviceAllow')
control = Path('/run/systemd/system.control/jellyfin.service.d/50-DevicePolicy.conf')
override = Path('/run/systemd/system/xe-gpu-watchdog.service.d/90-fault-replay.conf')
fixture = Path('/run/chill-gpu-fault-replay.log')
state = Path('/var/lib/chill-gpu-failover/state.json')
assert not control.exists() and not override.exists() and not fixture.exists(), 'unexpected preexisting test controls'
state_before = state.read_bytes() if state.exists() else None
commands = [line.partition('=')[2] for line in quiet('systemctl', 'cat', 'xe-gpu-watchdog').splitlines()
            if line.startswith('ExecStart=')]
assert len(commands) == 1 and 'gpu_failover.py' in commands[0], 'new containment service is not running'
validator = ['python3', str(ROOT / 'tests/verify-jellyfin-fallback.py'), '--selected', str(args.selected)]
started = time.monotonic()
try:
    run('systemctl', 'stop', 'xe-gpu-watchdog.timer')
    run('systemctl', 'set-property', '--runtime', 'jellyfin.service', 'DevicePolicy=closed')
    assert quiet('systemctl', 'show', 'jellyfin', '--value', '-p', 'DevicePolicy') == 'closed'
    run(*validator, '--output', str(OUTPUT / 'negative-gpu-denied'), '--expect-unavailable')
    fixture.write_text('xe 0000:83:00.0: [drm] CRITICAL: Xe has declared device as wedged.\n')
    fixture.chmod(0o644)
    override.parent.mkdir(parents=True, exist_ok=True)
    override.write_text('[Service]\nExecStart=\nExecStart=' + commands[0] + ' --replay-kernel-log ' + str(fixture) + '\n')
    run('systemctl', 'daemon-reload')
    run('systemctl', 'start', 'xe-gpu-watchdog.service')
    observed = api()
    assert observed['HardwareAccelerationType'] == 'none'
    assert observed['EnableHardwareEncoding'] is False
    for key in current.keys() - original.keys():
        assert current[key] == observed[key], f'unrelated encoding setting changed: {key}'
    assert json.loads(state.read_text())['source'] == 'operator-replay'
    def software_stream(number):
        run(*validator, '--output', str(OUTPUT / f'software-with-gpu-denied-{number}'), '--encoder', 'libx264')
    with ThreadPoolExecutor(max_workers=4) as executor:
        list(executor.map(software_stream, range(4)))
    assert pid_before == quiet('systemctl', 'show', 'jellyfin', '--value', '-p', 'MainPID')
    assert boot_before == Path('/proc/sys/kernel/random/boot_id').read_text()
    print('PASS: denied-GPU -> rejected hardware transcode -> actual sandboxed failover -> native CPU HLS; no media-server or host restart', flush=True)
finally:
    try:
        # Remove only the temporary controls this test owns. Restore live policy
        # before deleting the override, then verify the original configuration wins.
        run('systemctl', 'set-property', '--runtime', 'jellyfin.service', 'DevicePolicy=auto')
        control.unlink(missing_ok=True)
        override.unlink(missing_ok=True)
        fixture.unlink(missing_ok=True)
        run('systemctl', 'daemon-reload')
        assert quiet('systemctl', 'show', 'jellyfin', '--value', '-p', 'DevicePolicy') == 'auto'
        # Never re-enable acceleration if a REAL kernel GPU failure happened meanwhile.
        import importlib.util
        spec = importlib.util.spec_from_file_location('gpu_failover', ROOT / 'chill-automation/gpu/gpu_failover.py')
        assert spec is not None and spec.loader is not None
        policy = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(policy)
        real_fault = policy.gpu_failure(quiet('dmesg'))
        if not real_fault:
            observed = api()
            api(data={**observed, **original})
            restored = api()
            assert all(restored[key] == value for key, value in original.items())
            if state.exists():
                (OUTPUT / 'operator-replay-state.json').write_bytes(state.read_bytes())
                if state_before is None:
                    state.unlink()
                else:
                    state.write_bytes(state_before)
        else:
            print('REAL GPU failure detected; keep verified CPU fallback, do not restore hardware', flush=True)
    finally:
        run('systemctl', 'start', 'xe-gpu-watchdog.timer')
        run('systemctl', 'start', 'xe-gpu-watchdog.service')
    assert not real_fault, 'real hardware fault needs further diagnosis'

run(*validator, '--output', str(OUTPUT / 'hardware-restored'), '--encoder', 'h264_qsv')
assert pid_before == quiet('systemctl', 'show', 'jellyfin', '--value', '-p', 'MainPID')
assert boot_before == Path('/proc/sys/kernel/random/boot_id').read_text()
assert '--replay-kernel-log' not in quiet('systemctl', 'show', 'xe-gpu-watchdog', '--value', '-p', 'ExecStart')
print(json.dumps({'result': 'PASS', 'live_fault_containment_seconds': round(time.monotonic() - started, 2),
                  'same_jellyfin_process': True, 'same_host_boot': True,
                  'original_acceleration_restored': True, 'temporary_controls_removed': True}))
