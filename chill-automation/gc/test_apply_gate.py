"""Executable regression gate: planning evidence must never authorize deletion."""
import contextlib
import io
import json
import subprocess
import sys
import unittest
from types import SimpleNamespace
from unittest.mock import patch

import test_gc as safety

gc = safety.gc


class ApplyGateTests(unittest.TestCase):
    setUp = safety.SafetyTests.setUp

    def collector(self, *, outage=False, used=90):
        owner = self
        self.calls = []
        class Qbt:
            def get(inner, endpoint, **query):
                self.calls.append(('get', endpoint))
                return {'torrents/info': [owner.t], 'torrents/files': owner.files,
                        'torrents/properties': owner.props, 'app/preferences': owner.prefs}[endpoint]
            def post(inner, endpoint, **fields):
                self.calls.append(('post', endpoint))
        class Arr:
            def proofs(inner, h):
                if outage:
                    raise RuntimeError('secret-shaped diagnostic must not be printed')
                return owner.proofs
        def disk(path):
            self.calls.append(('disk', str(path)))
            return SimpleNamespace(used=used, total=100, free=100-used)
        return gc.Collector(Qbt(), [Arr()], self.guard, self.root/'manifest', self.policy,
                            disk=disk, deadline=0)

    def invoke(self, collector, **kwargs):
        output, errors = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(output), contextlib.redirect_stderr(errors):
            status = collector.run(**kwargs)
        return status, output.getvalue(), errors.getvalue()

    def test_apply_is_rejected_before_any_api_or_filesystem_inspection(self):
        status, out, err = self.invoke(self.collector(), apply=True)
        self.assertEqual(status, 2)
        self.assertEqual(self.calls, [])
        self.assertEqual(json.loads(err)['status'], 'apply-blocked')
        self.assertEqual(out, '')
        self.assertFalse((self.root/'manifest').exists())
        self.assertEqual(self.src.read_bytes(), b'episode1')
        self.assertEqual(self.dst.read_bytes(), b'episode1')

    def test_low_pressure_cannot_report_apply_as_success(self):
        status, _, err = self.invoke(self.collector(used=10), apply=True)
        self.assertEqual(status, 2)
        self.assertEqual(json.loads(err)['status'], 'apply-blocked')
        self.assertEqual(self.calls, [])

    def test_missing_mount_does_not_bypass_apply_gate(self):
        self.guard.online = False
        with patch.object(self.guard, 'check', side_effect=AssertionError('guard touched')):
            status, _, _ = self.invoke(self.collector(), apply=True)
        self.assertEqual(status, 2)
        self.assertEqual(self.calls, [])

    def test_corrupt_or_ambiguous_old_journal_is_never_replayed_or_overwritten(self):
        manifest = self.root/'manifest'
        quarantine = self.downloads/'quarantine'
        quarantine.mkdir()
        retained = quarantine/'unexpected'
        retained.write_bytes(b'unaccounted bytes')
        for record in (b'{"status":"intent"}\n', b'{"status":"metadata-sent"}\n',
                       b'{"status":"unlink-intent"}\n', b'{torn journal'):
            with self.subTest(record=record):
                manifest.write_bytes(record)
                for _ in range(2):
                    status, _, _ = self.invoke(self.collector(), apply=True)
                    self.assertEqual(status, 2)
                    self.assertEqual(self.calls, [])
                    self.assertEqual(manifest.read_bytes(), record)
                    self.assertEqual(retained.read_bytes(), b'unaccounted bytes')
                    self.assertEqual(self.src.read_bytes(), b'episode1')

    def test_planner_calls_it_candidate_not_transaction_eligible(self):
        status, out, err = self.invoke(self.collector())
        self.assertEqual(status, 0)
        row = json.loads(out)
        self.assertEqual(row['status'], 'dry-run-candidate')
        self.assertIs(row['apply_supported'], False)
        self.assertEqual(err, '')
        self.assertFalse((self.root/'manifest').exists())
        self.assertFalse(any(call[0] == 'post' for call in self.calls))

    def test_planner_evidence_outage_reports_error_without_state_write(self):
        status, _, err = self.invoke(self.collector(outage=True))
        self.assertEqual(status, 2)
        self.assertFalse((self.root/'manifest').exists())
        self.assertEqual(json.loads(err)['status'], 'evidence-error')
        self.assertNotIn('secret-shaped', err)
        self.assertFalse(any(call[0] == 'post' for call in self.calls))

    def test_http_client_has_no_mutation_method(self):
        self.assertFalse(hasattr(gc.HTTP, 'post'))

    def test_cli_apply_refusal_does_not_create_state_or_read_credentials(self):
        state = self.root/'new-state'
        run = subprocess.run([sys.executable, '-B', str(safety.NEW), '--apply',
                              '--state-dir', str(state), '--qbt-url', 'http://127.0.0.1:1',
                              '--mount', str(self.downloads)],
                             capture_output=True, text=True, timeout=5)
        self.assertEqual(run.returncode, 2)
        self.assertFalse(state.exists())
        self.assertEqual(json.loads(run.stderr)['status'], 'apply-blocked')
        self.assertEqual(run.stdout, '')

    def test_main_planner_does_not_create_state_or_lock(self):
        state = self.root/'new-state'
        class Config:
            def findtext(self, key): return 'synthetic-test-value'
        with patch.object(sys, 'argv', ['gc', '--state-dir', str(state)]), \
                patch.object(gc.ET, 'parse', return_value=Config()), \
                patch.object(gc.Collector, 'run', return_value=0):
            self.assertEqual(gc.main(), 0)
        self.assertFalse(state.exists())

    def test_apply_does_not_follow_state_symlink(self):
        victim = self.root/'retained-journal'
        victim.write_bytes(b'operator-owned recovery evidence')
        (self.root/'manifest').symlink_to(victim)
        status, _, _ = self.invoke(self.collector(), apply=True)
        self.assertEqual(status, 2)
        self.assertEqual(victim.read_bytes(), b'operator-owned recovery evidence')
        self.assertTrue((self.root/'manifest').is_symlink())
        self.assertEqual(self.calls, [])


if __name__ == '__main__':
    unittest.main()
