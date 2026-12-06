import os
from pathlib import Path
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]


class PreswitchStatus(unittest.TestCase):
    def run_preswitch(self, *, build=0, backup=0, rehearsal=0):
        with tempfile.TemporaryDirectory(prefix='preswitch-status-') as tmp:
            root = Path(tmp)
            bins = root / 'bin'
            bins.mkdir()
            events = root / 'events'
            output = root / 'preswitch-case.txt'
            # Reproduce the previous run's apparently passing rehearsal output.
            (root / 'start-rehearsal.txt').write_text('health=pass\n')
            commands = {
                'chown': 'exit 0',
                'sudo': 'if [ "$1" = -u ]; then shift 2; fi; exec "$@"',
                'nix': 'echo /synthetic/system; exit "$BUILD_RC"',
                'python3': 'if [ "$1" = - ]; then echo backup >> "$EVENTS"; exit "$BACKUP_RC"; fi; echo rehearsal_verdict=pass; exit 0',
                'rehearsal': 'echo rehearsal >> "$EVENTS"; exit "$REHEARSAL_RC"',
            }
            for name, body in commands.items():
                path = bins / name
                path.write_text('#!/bin/sh\n' + body + '\n')
                path.chmod(0o755)
            source = (ROOT / 'preswitch.sh').read_text()
            source = source.replace('/home/hal/.hermes/cache/scratch', str(root))
            source = source.replace('/home/hal/omniroute-live-release-20261102/start-rehearsal.txt', str(root / 'start-rehearsal.txt'))
            source = source.replace('/run/current-system/sw/bin/python3', str(bins / 'python3'))
            source = source.replace('/run/current-system/sw/bin/bash /home/hal/omniroute-safety-stop-release-20261101-driver/start-rehearsal.sh', str(bins / 'rehearsal'))
            script = root / 'preswitch.sh'
            script.write_text(source)
            env = os.environ.copy()
            env.update(PATH=str(bins) + os.pathsep + env['PATH'], CANDIDATE=str(root),
                       EVENTS=str(events), BUILD_RC=str(build), BACKUP_RC=str(backup),
                       REHEARSAL_RC=str(rehearsal))
            result = subprocess.run(['bash', str(script), 'case'], env=env, capture_output=True, text=True, timeout=10)
            return result, output.read_text(), events.read_text() if events.exists() else ''

    def test_failed_build_with_output_cannot_reach_backup(self):
        result, out, events = self.run_preswitch(build=23)
        self.assertEqual(result.returncode, 23)
        self.assertIn('preswitch=FAILED build rc=23', out)
        self.assertNotIn('backup', events)
        self.assertNotIn('preswitch_complete=1', out)

    def test_failed_backup_cannot_start_rehearsal(self):
        result, out, events = self.run_preswitch(backup=24)
        self.assertEqual(result.returncode, 24)
        self.assertIn('preswitch=FAILED backup rc=24', out)
        self.assertIn('backup', events)
        self.assertNotIn('rehearsal', events)
        self.assertNotIn('preswitch_complete=1', out)

    def test_failed_rehearsal_cannot_reuse_passing_receipt(self):
        result, out, events = self.run_preswitch(rehearsal=25)
        self.assertEqual(result.returncode, 25)
        self.assertIn('preswitch=FAILED rehearsal rc=25', out)
        self.assertIn('rehearsal', events)
        self.assertNotIn('preswitch_complete=1', out)

    def test_success_control(self):
        result, out, events = self.run_preswitch()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn('preswitch_complete=1', out)
        self.assertEqual(events.splitlines(), ['backup', 'rehearsal'])


if __name__ == '__main__':
    unittest.main()
