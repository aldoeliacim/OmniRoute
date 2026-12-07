import os
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]


class PreswitchEnvSafety(unittest.TestCase):
    def run_case(self, kind):
        with tempfile.TemporaryDirectory(prefix='env-safety-', dir=tempfile.gettempdir()) as tmp:
            root = Path(tmp)
            source = root / 'source.sqlite'
            with sqlite3.connect(source) as db:
                db.execute('CREATE TABLE t (x)')
                db.execute('INSERT INTO t VALUES (1)')
            envfile = root / 'source.env'
            if kind == 'symlink':
                target = root / 'target'
                target.write_text('SYNTHETIC=target\n')
                envfile.symlink_to(target)
            elif kind == 'fifo':
                os.mkfifo(envfile)
            else:
                envfile.write_text('SYNTHETIC=original\n')
            script = (ROOT / 'preswitch.sh').read_text().split("<<'EOF'", 1)[1].split('\n', 1)[1].split('\nEOF', 1)[0]
            script = script.replace('/var/lib/omniroute/storage.sqlite', str(source)).replace('/var/lib/omniroute/.env', str(envfile))
            if kind == 'destination':
                hook = f'''\n_real_mkdir = os.mkdir\ndef injected_mkdir(path, *a, **kw):\n    result = _real_mkdir(path, *a, **kw)\n    if os.fspath(path) == sys.argv[1]:\n        os.symlink({str(envfile)!r}, os.path.join(path, '.env'))\n    return result\nos.mkdir = injected_mkdir\n'''
                script = script.replace("b=sys.argv[1]", hook + "\nb=sys.argv[1]", 1)
            if kind == 'substitute':
                replacement = root / 'replacement'
                replacement.write_text('SYNTHETIC=replacement\n')
                # Switch the actual source directory entry at the first source open,
                # after any pathname preflight but before the kernel opens it.
                hook = f'''\nimport builtins\n_real_open = builtins.open\n_real_os_open = os.open\n_swapped = False\ndef swap(path):\n    global _swapped\n    if not _swapped and os.fspath(path) == {str(envfile)!r}:\n        _swapped = True\n        os.replace({str(replacement)!r}, {str(envfile)!r})\ndef wrapped_open(path, *a, **kw):\n    swap(path)\n    return _real_open(path, *a, **kw)\ndef wrapped_os_open(path, *a, **kw):\n    swap(path)\n    return _real_os_open(path, *a, **kw)\nbuiltins.open = wrapped_open\nos.open = wrapped_os_open\n'''
                script = script.replace("b=sys.argv[1]", hook + "\nb=sys.argv[1]", 1)
            dest = root / 'backup'
            result = subprocess.run([sys.executable, '-I', '-c', script, str(dest)], capture_output=True, text=True, timeout=5)
            copied = dest / '.env'
            return result, copied.read_bytes() if copied.is_file() else None, (copied.stat().st_mode & 0o777) if copied.is_file() else None

    def test_real_worker_failure_stops_preswitch_before_rehearsal(self):
        with tempfile.TemporaryDirectory(prefix='env-preswitch-', dir=tempfile.gettempdir()) as tmp:
            root = Path(tmp)
            bins = root / 'bin'
            bins.mkdir()
            source = root / 'source.sqlite'
            with sqlite3.connect(source) as db:
                db.execute('CREATE TABLE t (x)')
            target = root / 'target'
            target.write_text('SYNTHETIC=1\n')
            (root / 'source.env').symlink_to(target)
            (root / 'backups').mkdir()
            for name, body in {
                'chown': 'exit 0',
                'sudo': 'shift 2; exec "$@"',
                'nix': 'echo /synthetic/system',
                'rehearsal': 'touch "$EVENTS"',
            }.items():
                path = bins / name
                path.write_text('#!/bin/sh\n' + body + '\n')
                path.chmod(0o755)
            script = (ROOT / 'preswitch.sh').read_text()
            for old, new in [
                ('/home/hal/.hermes/cache/scratch', str(root)),
                ('/var/backups/omniroute', str(root / 'backups')),
                ('/var/lib/omniroute/storage.sqlite', str(source)),
                ('/var/lib/omniroute/.env', str(root / 'source.env')),
                ('/run/current-system/sw/bin/python3', sys.executable),
                ('/run/current-system/sw/bin/bash /home/hal/omniroute-safety-stop-release-20261101-driver/start-rehearsal.sh', str(bins / 'rehearsal')),
            ]:
                script = script.replace(old, new)
            path = root / 'preswitch.sh'
            path.write_text(script)
            env = dict(os.environ, PATH=str(bins) + os.pathsep + os.environ['PATH'], CANDIDATE=str(root), EVENTS=str(root / 'events'))
            result = subprocess.run(['bash', str(path), 'case'], env=env, capture_output=True, text=True, timeout=5)
            receipt = (root / 'preswitch-case.txt').read_text()
            self.assertNotEqual(result.returncode, 0)
            self.assertIn('preswitch=FAILED backup rc=', receipt)
            self.assertNotIn('preswitch_complete=1', receipt)
            self.assertFalse((root / 'events').exists())

    def test_regular_source_copies_with_private_mode(self):
        result, data, mode = self.run_case('regular')
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(data, b'SYNTHETIC=original\n')
        self.assertEqual(mode, 0o600)

    def test_replay_6ede11ea_symlink_refused(self):
        result, data, _ = self.run_case('symlink')
        self.assertNotEqual(result.returncode, 0)
        self.assertIsNone(data)

    def test_substituted_regular_source_refused(self):
        result, data, _ = self.run_case('substitute')
        self.assertNotEqual(result.returncode, 0)
        self.assertIsNone(data)

    def test_existing_destination_is_not_overwritten(self):
        result, data, _ = self.run_case('destination')
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(data, b'SYNTHETIC=original\n')

    def test_fifo_refused_without_waiting_for_writer(self):
        result, data, _ = self.run_case('fifo')
        self.assertNotEqual(result.returncode, 0)
        self.assertIsNone(data)


if __name__ == '__main__':
    unittest.main()
