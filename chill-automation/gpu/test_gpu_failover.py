import importlib.util
from contextlib import closing
import http.server
import json
import pathlib
import sqlite3
import tempfile
import threading
import unittest
import urllib.error

ROOT = pathlib.Path(__file__).resolve().parents[2]
POLICY = pathlib.Path(__file__).with_name('gpu_failover.py')

class ContainmentContract(unittest.TestCase):
    def test_gpu_watchdog_cannot_request_a_host_reboot(self):
        source = (ROOT / 'gpu-watchdog.nix').read_text()
        self.assertNotIn('/bin/systemctl reboot', source,
                         'a GPU fault must not reboot the media host')

    def test_failover_implementation_exists(self):
        self.assertTrue(POLICY.is_file(), 'missing verified CPU failover implementation')

class FailoverPolicy(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if not POLICY.exists():
            raise unittest.SkipTest('implementation not written yet; contract tests stay RED')
        spec = importlib.util.spec_from_file_location('gpu_failover', POLICY)
        assert spec is not None and spec.loader is not None
        cls.policy = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(cls.policy)

    def test_detection_matrix(self):
        for count in (0, 1, 400, 401, 500):
            for pci in ('0000:83:00.0', '0000:00:02.0'):
                for driver in ('xe', 'other'):
                    text = '\n'.join(f'{driver} {pci}: [drm] GT1: trying reset' for _ in range(count))
                    with self.subTest(count=count, pci=pci, driver=driver):
                        expected = count > 400 and pci == '0000:83:00.0' and driver == 'xe'
                        self.assertEqual(bool(self.policy.gpu_failure(text)), expected)

    def test_wedge_is_detected_without_waiting_for_log_saturation(self):
        text = 'xe 0000:83:00.0: [drm] *ERROR* CRITICAL: Xe has declared device as wedged.'
        self.assertTrue(self.policy.gpu_failure(text))

    def test_old_history_outside_tail_does_not_retrigger(self):
        old = 'xe 0000:83:00.0: [drm] device is wedged.\n'
        self.assertFalse(self.policy.gpu_failure(old + 'healthy unrelated message\n' * 500))

    def test_software_plan_changes_only_hardware_controls(self):
        before = {'HardwareAccelerationType': 'qsv', 'EnableHardwareEncoding': True,
                  'EncoderPreset': 'veryfast', 'ArbitraryFutureSetting': {'preserve': 7}}
        unchanged = json.loads(json.dumps(before))
        after = self.policy.software_config(before)
        self.assertEqual(before, unchanged)
        self.assertEqual(after['HardwareAccelerationType'], 'none')
        self.assertFalse(after['EnableHardwareEncoding'])
        for key in before.keys() - {'HardwareAccelerationType', 'EnableHardwareEncoding'}:
            self.assertEqual(before[key], after[key])
        self.assertEqual(self.policy.software_config(after), after)

    def test_unknown_missing_acceleration_config_is_rejected(self):
        with self.assertRaises(ValueError):
            self.policy.software_config({'EncoderPreset': 'veryfast'})

class ApiFailover(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        spec = importlib.util.spec_from_file_location('gpu_failover', POLICY)
        assert spec is not None and spec.loader is not None
        cls.policy = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(cls.policy)

    def setUp(self):
        self.scratch = tempfile.TemporaryDirectory()
        self.addCleanup(self.scratch.cleanup)
        self.directory = pathlib.Path(self.scratch.name)
        self.database = self.directory / 'fixture.db'
        with closing(sqlite3.connect(self.database)) as connection:
            connection.execute('CREATE TABLE ApiKeys (AccessToken TEXT)')
            connection.execute('INSERT INTO ApiKeys VALUES (?)', ('fixture-key',))
            connection.commit()
        self.config = {'HardwareAccelerationType': 'qsv', 'EnableHardwareEncoding': True,
                       'PreservedUnrelatedOption': {'future': 7}}
        self.calls = []
        self.ignore_write = False
        self.drop_ack = False
        self.intent_present = False
        owner = self

        class Handler(http.server.BaseHTTPRequestHandler):
            def log_message(self, format, *args):
                pass

            def do_GET(self):
                owner.calls.append(('GET', self.path))
                if self.path != '/System/Configuration/encoding' or self.headers.get('X-Emby-Token') != 'fixture-key':
                    self.send_error(403)
                    return
                self.send_response(200)
                self.end_headers()
                self.wfile.write(json.dumps(owner.config).encode())

            def do_POST(self):
                owner.calls.append(('POST', self.path))
                value = json.loads(self.rfile.read(int(self.headers['Content-Length'])))
                state = owner.directory / 'state' / 'state.json'
                owner.intent_present = state.exists() and json.loads(state.read_text())['status'] == 'pending'
                if not owner.ignore_write:
                    owner.config = value
                if owner.drop_ack:
                    self.close_connection = True
                    return
                self.send_response(204)
                self.end_headers()

        self.server = http.server.ThreadingHTTPServer(('127.0.0.1', 0), Handler)
        self.thread = threading.Thread(target=self.server.serve_forever)
        self.thread.start()
        self.addCleanup(self.close_server)

    def close_server(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join()

    def run_guard(self, fault=True):
        text = 'xe 0000:83:00.0: [drm] device is wedged.' if fault else 'healthy'
        return self.policy.contain_failure(text, self.database, self.directory / 'state',
                                          f'http://127.0.0.1:{self.server.server_port}')

    def test_healthy_never_reads_or_writes_the_api(self):
        self.assertIn('healthy', self.run_guard(False))
        self.assertEqual(self.calls, [])

    def test_fault_changes_settings_once_and_verifies_readback(self):
        self.assertIn('verified', self.run_guard())
        self.assertTrue(self.intent_present)
        self.assertEqual(self.config['HardwareAccelerationType'], 'none')
        self.assertFalse(self.config['EnableHardwareEncoding'])
        self.assertEqual(self.config['PreservedUnrelatedOption'], {'future': 7})
        self.assertEqual([m for m, _ in self.calls], ['GET', 'POST', 'GET'])
        self.assertIn('verified', self.run_guard())
        self.assertEqual(sum(m == 'POST' for m, _ in self.calls), 1)

    def test_http_success_without_actual_change_is_rejected(self):
        self.ignore_write = True
        with self.assertRaisesRegex(RuntimeError, 'NOT verified'):
            self.run_guard()
        state = json.loads((self.directory / 'state' / 'state.json').read_text())
        self.assertEqual(state['status'], 'pending')
        self.ignore_write = False
        self.assertIn('verified', self.run_guard())

    def test_lost_acknowledgement_is_reconciled_without_duplicate_write(self):
        self.drop_ack = True
        self.assertIn('verified', self.run_guard())
        self.assertIn('verified', self.run_guard())
        self.assertEqual(sum(m == 'POST' for m, _ in self.calls), 1)

    def test_authentication_error_closes_its_http_response(self):
        with closing(sqlite3.connect(self.database)) as connection:
            connection.execute('UPDATE ApiKeys SET AccessToken = ?', ('invalid-fixture-key',))
            connection.commit()
        with self.assertRaises(urllib.error.HTTPError) as raised:
            self.run_guard()
        self.assertEqual(raised.exception.code, 403)
        self.assertTrue(raised.exception.closed, 'HTTP error response leaked')
        self.assertEqual(self.config['HardwareAccelerationType'], 'qsv')

    def test_monitor_never_automatically_restores_hardware(self):
        self.run_guard()
        self.calls.clear()
        self.run_guard(False)
        self.assertEqual(self.config['HardwareAccelerationType'], 'none')
        self.assertEqual(self.calls, [])


if __name__ == '__main__':
    unittest.main()
