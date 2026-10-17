"""Contain the known xe failure: change Jellyfin to software, never reset the host.

Only a confirmed target-GPU failure changes settings. Restoring acceleration is
an operator decision after validation; this monitor never automatically toggles
it back. The systemd sandbox denies host reboot and device-control privileges.
"""
import argparse
from collections import deque
from contextlib import closing
import json
import os
from pathlib import Path
import re
import sqlite3
import subprocess
import tempfile
import urllib.error
import urllib.request

GPU = re.compile(r'\bxe\s+0000:83:00\.0:')
WEDGE = re.compile(r'\b(?:declared .*wedged|device (?:is |as )?wedged)\b', re.I)
ENCODING = '/System/Configuration/encoding'


def gpu_failure(text):
    lines = text.splitlines()[-500:]
    target = [line for line in lines if GPU.search(line)]
    if any(WEDGE.search(line) for line in target):
        return 'target GPU declared wedged'
    hits = sum('trying reset' in line for line in target)
    return f'target GPU reset storm ({hits}/500)' if hits > 400 else None


def software_config(current):
    if (not isinstance(current.get('HardwareAccelerationType'), str)
            or not isinstance(current.get('EnableHardwareEncoding'), bool)):
        raise ValueError('unrecognized Jellyfin encoding configuration')
    return {**current, 'HardwareAccelerationType': 'none', 'EnableHardwareEncoding': False}


def atomic_state(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, name = tempfile.mkstemp(prefix='.pending-', dir=path.parent)
    try:
        with os.fdopen(fd, 'w') as stream:
            json.dump(value, stream, sort_keys=True)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(name, path)
    finally:
        Path(name).unlink(missing_ok=True)


def api(base, token, data=None):
    request = urllib.request.Request(
        base + ENCODING,
        data=None if data is None else json.dumps(data).encode(),
        headers={'X-Emby-Token': token, 'Content-Type': 'application/json'},
        method='GET' if data is None else 'POST',
    )
    try:
        with urllib.request.urlopen(request, timeout=5) as response:
            body = response.read(1024 * 1024)
            return json.loads(body) if body else None
    except urllib.error.HTTPError as error:
        error.close()
        raise


def contain_failure(text, database, state_dir, base='http://127.0.0.1:8096', source='kernel'):
    reason = gpu_failure(text)
    if reason is None:
        return 'healthy; no settings changed'
    with closing(sqlite3.connect(f'file:{database}?mode=ro', uri=True)) as connection:
        row = connection.execute('SELECT AccessToken FROM ApiKeys LIMIT 1').fetchone()
    if not row:
        raise RuntimeError('no configured Jellyfin API key; cannot verify fallback')
    token = row[0]
    current = api(base, token)
    if not isinstance(current, dict):
        raise ValueError('invalid encoding configuration response')
    desired = software_config(current)
    state_path = Path(state_dir) / 'state.json'
    state = json.loads(state_path.read_text()) if state_path.exists() else {}
    if current != desired:
        # Record intent BEFORE the write: a lost HTTP acknowledgement is not proof
        # that nothing changed. A subsequent GET always reconciles the outcome.
        state.update(reason=reason, source=source, status='pending', original={
            key: current[key] for key in ('HardwareAccelerationType', 'EnableHardwareEncoding')})
        atomic_state(state_path, state)
        try:
            api(base, token, desired)
        except OSError:
            # The server may have applied the write before losing its response.
            # Read back instead of blindly repeating it or claiming a failure.
            pass
    verified = api(base, token)
    if (not isinstance(verified, dict)
            or verified.get('HardwareAccelerationType') != 'none'
            or verified.get('EnableHardwareEncoding') is not False):
        raise RuntimeError('software fallback NOT verified; next timer run must retry')
    state.update(reason=reason, source=source, status='software-verified')
    atomic_state(state_path, state)
    return f'{reason}; software fallback verified; no host action requested'


def kernel_tail(command):
    # Bound retained log memory even when the ring buffer is saturated. The unit
    # timeout bounds the producer; no GPU probe subprocess can stick in a driver.
    with subprocess.Popen([command], stdout=subprocess.PIPE, text=True,
                          errors='replace') as producer:
        assert producer.stdout is not None
        tail = deque(producer.stdout, maxlen=500)
        if producer.wait() != 0:
            raise RuntimeError('kernel log unavailable; cannot determine GPU health')
    return ''.join(tail)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--dmesg', required=True)
    parser.add_argument('--database', default='/var/lib/jellyfin/data/jellyfin.db')
    parser.add_argument('--state-dir', default='/var/lib/chill-gpu-failover')
    parser.add_argument('--replay-kernel-log', type=Path,
                        help='explicit operator fault-replay test; never enabled in the timer')
    args = parser.parse_args()
    text = args.replay_kernel_log.read_text() if args.replay_kernel_log else kernel_tail(args.dmesg)
    print(contain_failure(text, args.database, args.state_dir,
                          source='operator-replay' if args.replay_kernel_log else 'kernel'))


if __name__ == '__main__':
    main()
