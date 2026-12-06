import os
from pathlib import Path
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]


class NativeSwitchStatus(unittest.TestCase):
    def run_switch(self, new_rc=0, old_rc=0, new_health=True, old_health=True,
                   profile_new_rc=0, profile_old_rc=0, receipt_change=False, restore_fail=False):
        # Execute the complete actual shell program, relocating only fixed host paths.
        with tempfile.TemporaryDirectory(prefix='native-switch-') as tmp:
            root = Path(tmp)
            bins = root / 'bin'
            bins.mkdir()
            old, new = root / 'old', root / 'new'
            for system, label in ((old, 'old'), (new, 'new')):
                (system / 'bin').mkdir(parents=True)
                unit = system / 'etc/systemd/system/omniroute.service'
                unit.parent.mkdir(parents=True)
                unit.write_text('migration-receipt.json sha256-' + ('new' if label == 'new' and receipt_change else 'old') + '\n')
                switch = system / 'bin/switch-to-configuration'
                switch.write_text('#!/bin/bash\necho switch-' + label + ' >> "$EVENTS"\nln -sfn "$' + label.upper() + '" "$CURRENT"\nexit "$' + label.upper() + '_RC"\n')
                switch.chmod(0o755)
            (root / 'current').symlink_to(old)
            receipt = root / 'receipt.json'
            receipt.write_text('{"version": 1, "old": true}\n')
            (root / 'preswitch-case.txt').write_text(f'preswitch_complete=1\nrehearsal_verdict=pass\nsystem={new}\n')
            commands = {
                'chown': 'exit 0', 'sleep': 'exit 0',
                'systemctl': 'case "$*" in *is-active*) echo active;; *MainPID*) echo 12;; *) if [ -f "$EVENTS" ] && { [ "$(readlink -f "$CURRENT")" = "$NEW" ] || grep -q switch-old "$EVENTS"; }; then echo 101; else echo 100; fi;; esac',
                'curl': 'case "$(readlink -f "$CURRENT")" in "$NEW") h=$NEW_HEALTH;; *) h=$OLD_HEALTH;; esac; [ "$h" = 1 ] && echo 200 || echo 500',
                'nix-env': 'for last; do :; done; echo profile-$(basename "$last") >> "$EVENTS"; if [ "$last" = "$NEW" ]; then exit "$PROFILE_NEW_RC"; else exit "$PROFILE_OLD_RC"; fi',
                'sudo': 'exit 0',
                'install': '[ "$RESTORE_FAIL" = 1 ] && exit 42; for arg; do prev=$last; last=$arg; done; cp "$prev" "$last"',
            }
            for name, body in commands.items():
                p = bins / name
                p.write_text('#!/bin/sh\n' + body + '\n')
                p.chmod(0o755)
            python = root / 'python'
            python.write_text('#!/bin/sh\ncp "$RECEIPT_FIXTURE" "$4" || exit 1\nprintf \'{"version":1,"new":true}\\n\' > "$RECEIPT_FIXTURE"\n')
            python.chmod(0o755)
            source = (ROOT / 'switch.sh').read_text()
            source = source.replace('/home/hal/.hermes/cache/scratch', str(root))
            source = source.replace('/run/current-system/sw/bin/python3', str(python))
            source = source.replace('/run/current-system', str(root / 'current'))
            source = source.replace('/etc/omniroute/migration-receipt.json', str(receipt))
            script = root / 'switch.sh'
            script.write_text(source)
            env = os.environ.copy()
            env.update(PATH=str(bins) + os.pathsep + env['PATH'], OLD=str(old), NEW=str(new),
                       CURRENT=str(root / 'current'), EVENTS=str(root / 'events'), RECEIPT_FIXTURE=str(receipt),
                       OLD_RC=str(old_rc), NEW_RC=str(new_rc), PROFILE_NEW_RC=str(profile_new_rc),
                       PROFILE_OLD_RC=str(profile_old_rc), OLD_HEALTH=str(int(old_health)),
                       NEW_HEALTH=str(int(new_health)), RESTORE_FAIL=str(int(restore_fail)))
            result = subprocess.run(['bash', str(script), 'case', str(new)], env=env,
                                    capture_output=True, text=True, timeout=15)
            events = (root / 'events').read_text() if (root / 'events').exists() else ''
            return result, events, receipt.read_text()

    def test_failed_native_switch_with_healthy_new_system_rolls_back(self):
        result, events, _ = self.run_switch(new_rc=23)
        self.assertNotEqual(result.returncode, 0, result.stdout)
        self.assertIn('switch_to_configuration_rc=23', result.stdout)
        self.assertNotIn('switch=OK', result.stdout)
        self.assertIn('switch-old', events)
        self.assertIn('rollback=OK', result.stdout)

    def test_success_and_unhealthy_activation(self):
        result, events, _ = self.run_switch()
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn('switch=OK', result.stdout)
        self.assertNotIn('switch-old', events)
        result, events, _ = self.run_switch(new_health=False)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('switch-old', events)
        self.assertIn('rollback=OK', result.stdout)

    def test_profile_failure_does_not_run_native_switch_but_rolls_back(self):
        result, events, _ = self.run_switch(profile_new_rc=19)
        self.assertNotEqual(result.returncode, 0, result.stdout)
        self.assertNotIn('switch-new', events)
        self.assertIn('switch-old', events)

    def test_rollback_failure_not_called_ok_even_when_healthy(self):
        result, events, _ = self.run_switch(new_rc=23, old_rc=27)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('rollback_switch_rc=27', result.stdout)
        self.assertNotIn('rollback=OK', result.stdout)
        result, events, _ = self.run_switch(new_rc=23, old_health=False)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('rollback=UNHEALTHY', result.stdout)

    def test_rollback_profile_failure_still_attempts_activation(self):
        result, events, _ = self.run_switch(new_rc=23, profile_old_rc=29)
        self.assertNotEqual(result.returncode, 0, result.stdout)
        self.assertIn('profile-old', events)
        self.assertIn('switch-old', events)
        self.assertIn('rollback_profile_rc=29', result.stdout)
        self.assertNotIn('rollback=OK', result.stdout)

    def test_receipt_restore_failure_does_not_skip_rollback_or_claim_success(self):
        result, events, receipt = self.run_switch(new_rc=23, receipt_change=True, restore_fail=True)
        self.assertNotEqual(result.returncode, 0, result.stdout)
        self.assertIn('switch-old', events)
        self.assertNotIn('receipt_restored_from=', result.stdout)
        self.assertNotIn('rollback=OK', result.stdout)
        self.assertIn('"new":true', receipt)

    def test_receipt_restored_on_failure(self):
        result, events, receipt = self.run_switch(new_rc=23, receipt_change=True)
        self.assertNotEqual(result.returncode, 0, result.stdout)
        self.assertIn('receipt_restored_from=', result.stdout)
        self.assertIn('"old": true', receipt)
        self.assertIn('switch-old', events)
        self.assertIn('rollback=OK', result.stdout)


if __name__ == '__main__':
    unittest.main()
