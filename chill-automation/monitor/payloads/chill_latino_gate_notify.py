#!/usr/bin/env python3
"""Explicit send-then-ack consumer. stdout is ALWAYS empty (no cron auto-delivery).

Configure CHILL_NOTIFY_TARGET with an explicit platform:chat_id, or supply a
trusted sender argv JSON in CHILL_SENDER_JSON. Sender stdin is message text;
exit 0 MUST mean backend-accepted delivery. No shell evaluation of the sender.
"""
import argparse
import fcntl
import json
import os
from pathlib import Path
import re
import shlex
import subprocess
import sys


def command_from_env(name, default):
    value = json.loads(os.environ[name]) if name in os.environ else default
    if not isinstance(value, list) or not value or any(not isinstance(x, str) or not x for x in value):
        raise ValueError(f'{name} must be a nonempty JSON argv array')
    return value


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--host', default='huitecoya')
    parser.add_argument('--remote-script', default='/opt/chill/latino-gate/chill_latino_gate.py')
    parser.add_argument('--state-dir', default='/var/lib/chill-latino-gate')
    parser.add_argument('--max-messages', type=int, default=20)
    args = parser.parse_args(argv)
    if args.max_messages <= 0:
        raise ValueError('--max-messages must be positive')
    target = os.environ.get('CHILL_NOTIFY_TARGET', '')
    if 'CHILL_SENDER_JSON' not in os.environ and (':' not in target or not target.split(':',1)[1]):
        raise ValueError('CHILL_NOTIFY_TARGET must be an explicit platform:chat_id (no home-channel fallback)')
    sender = command_from_env('CHILL_SENDER_JSON', ['hermes','send','--quiet','--to',target,'--file','-'])
    ssh = command_from_env('CHILL_SSH_JSON', ['ssh','-o','ConnectTimeout=10','-o','BatchMode=yes'])
    lockpath = Path(os.environ.get('CHILL_NOTIFY_LOCK', str(Path.home()/'.local/state/chill-latino-notify.lock')))
    lockpath.parent.mkdir(parents=True, exist_ok=True)

    def remote(action, ids=None):
        cmd = shlex.join(['sudo','-n','python3',args.remote_script,action,'--state-dir',args.state_dir,'--limit','1'])
        result = subprocess.run([*ssh,args.host,cmd], input=json.dumps(ids) if ids is not None else '',
                                text=True, capture_output=True, timeout=60)
        if result.returncode:
            raise RuntimeError(f'remote {action} failed (exit {result.returncode}); pending preserved')
        return json.loads(result.stdout)

    def peek():
        rows = remote('peek')
        if not isinstance(rows, list) or any(not isinstance(r, dict) or not isinstance(r.get('body'), str) or not r['body'] or not isinstance(r.get('id'), str) or not re.fullmatch('[0-9a-f]{64}', r['id']) for r in rows):
            raise ValueError('malformed remote outbox; no send or ack')
        return rows

    with lockpath.open('a') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        for _ in range(args.max_messages):
            rows = peek()
            if not rows:
                break
            item = rows[0]
            # Stable ID accompanies retry; exactly-once delivery is not claimed.
            body = f'[chill-latino:{item["id"]}]\n{item["body"]}'
            result = subprocess.run(sender, input=body, capture_output=True, text=True, timeout=120)
            if result.returncode:
                raise RuntimeError(f'sender failed (exit {result.returncode}); pending preserved')
            receipt = remote('ack', [item['id']])
            if receipt != {'acked':[item['id']]}:
                raise RuntimeError('invalid ack receipt; delivery may repeat')
            if any(r['id'] == item['id'] for r in peek()):
                raise RuntimeError('ack readback still pending; delivery may repeat')
    return 0


if __name__ == '__main__':
    try:
        sys.exit(main())
    except Exception as exc:
        # Never relay subprocess stdout/stderr (may contain private bodies/tokens).
        print(f'chill Latino delivery failed: {type(exc).__name__}: {exc}', file=sys.stderr)
        sys.exit(1)
