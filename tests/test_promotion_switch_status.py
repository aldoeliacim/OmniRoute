import os
from pathlib import Path
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]


class PromotionFinalPath(unittest.TestCase):
    def test_privileged_children_use_fixed_root_authority(self):
        source = (ROOT / 'promote.sh').read_text()
        self.assertIn('sudo -n /var/lib/omniroute-promotion/root-promotion-gate.py preswitch', source)
        self.assertIn('sudo -n /var/lib/omniroute-promotion/root-promotion-gate.py switch', source)
        self.assertNotIn('bash "$D/preswitch.sh"', source)
        self.assertNotIn('bash "$D/switch.sh"', source)

    def run_final_path(self, preswitch_rc, switch_rc, mutant=None):
        # Execute the actual final integration loop, with only its dependencies
        # relocated to disposable local fixtures. The production stop remains intact.
        source = (ROOT / 'promote.sh').read_text()
        loop = source[source.index('OWN=$(git -C') :]
        if mutant == 'switch':
            loop = loop.replace(' || stop "switch rc=$rc"', '')
        if mutant == 'preswitch':
            loop = loop.replace(' || stop "preswitch rc=$rc"', '')
        with tempfile.TemporaryDirectory(prefix='promotion-status-') as tmp:
            root = Path(tmp)
            bindir = root / 'bin'
            bindir.mkdir()
            (root / 'preswitch.sh').write_text('#!/bin/bash\nexit "$PRE_RC"\n')
            (root / 'switch.sh').write_text('#!/bin/bash\ntouch "$SWITCH_CALLED"\necho switch=OK\nexit "$SWITCH_RC"\n')
            for name, body in {
                'sudo': 'shift; exec "$@"',
                'gitstub': 'case "$*" in *status*) exit 0;; *"rev-parse HEAD^{tree}"*) echo tree;; *"rev-parse main"*) echo commit;; esac',
                'systemctl': 'echo active',
                'curl': 'echo 200',
            }.items():
                path = bindir / name
                path.write_text('#!/bin/sh\n' + body + '\n')
                path.chmod(0o755)
            (root / 'preswitch-commit.txt').write_text('rehearsal_verdict=pass\nsystem=fixture\n')
            loop = loop.replace('/home/hal/.hermes/cache/scratch/preswitch-$T.txt', str(root / 'preswitch-$T.txt'))
            loop = loop.replace('/var/lib/omniroute-promotion/root-promotion-gate.py preswitch', 'bash "$D/preswitch.sh"')
            loop = loop.replace('/var/lib/omniroute-promotion/root-promotion-gate.py switch', 'bash "$D/switch.sh"')
            prelude = '''set -o pipefail
NC=fixture NBASE=base D="$FIXTURE" S="$FIXTURE" G=gitstub
git() { case "$*" in *rev-list*) :;; *"rev-parse --short HEAD"*) echo commit;; *"rev-parse HEAD^{tree}"*) echo tree;; *"rev-parse HEAD"*) echo commit;; esac; }
step() { echo "$*"; }
stop() { echo "STOP: $*"; exit 1; }
verify_nc() { echo unexpected-verification; exit 99; }
'''
            script = root / 'runner.sh'
            script.write_text(prelude + loop)
            env = os.environ.copy()
            env.update(FIXTURE=str(root), PRE_RC=str(preswitch_rc), SWITCH_RC=str(switch_rc),
                       SWITCH_CALLED=str(root / 'called'), PATH=str(bindir) + os.pathsep + env['PATH'])
            result = subprocess.run(['bash', str(script)], env=env, capture_output=True, text=True, timeout=10)
            return result, (root / 'called').exists()

    def test_switch_failure_cannot_report_chain_complete(self):
        result, called = self.run_final_path(0, 23)
        self.assertTrue(called)
        self.assertNotEqual(result.returncode, 0, result.stdout)
        self.assertIn('switch rc=23', result.stdout)
        self.assertNotIn('chain complete', result.stdout)

    def test_preswitch_failure_cannot_use_stale_passing_receipt(self):
        result, called = self.run_final_path(24, 0)
        self.assertFalse(called, result.stdout)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('preswitch rc=24', result.stdout)
        self.assertNotIn('chain complete', result.stdout)

    def test_successful_children_complete(self):
        result, called = self.run_final_path(0, 0)
        self.assertTrue(called)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn('chain complete', result.stdout)

    def test_removed_failure_guards_are_detected(self):
        for mutant, pre, switch in [('preswitch', 24, 0), ('switch', 0, 23)]:
            with self.subTest(mutant=mutant):
                result, called = self.run_final_path(pre, switch, mutant)
                self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
                self.assertTrue(called)
                self.assertIn('chain complete', result.stdout)


if __name__ == '__main__':
    unittest.main()
