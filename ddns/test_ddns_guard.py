import importlib.util
import pathlib
import unittest


class GuardTests(unittest.TestCase):
    def guard(self):
        path = pathlib.Path(__file__).with_name('ddns_guard.py')
        self.assertTrue(path.exists(), 'Missing fail-closed DDNS postcondition guard')
        spec = importlib.util.spec_from_file_location('ddns_guard', path)
        assert spec is not None and spec.loader is not None
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        return module

    def record(self, **changes):
        return dict(id='record-id', type='A', name='chill.watch',
                    content='8.8.4.4', proxied=False, ttl=300, **changes)

    def test_healthy_record_is_noop(self):
        calls = []
        def api(method, body=None):
            calls.append((method, body))
            return self.record()
        self.guard().reconcile(api, '8.8.4.4', 'record-id')
        self.assertEqual(calls, [('GET', None)])

    def test_drift_is_repaired_and_read_back(self):
        current = self.record()
        current.update(content='8.8.8.8', proxied=True)
        calls = []
        def api(method, body=None):
            calls.append((method, body))
            result = dict(current)
            if method == 'PATCH':
                assert body is not None
                current.update(body)
            return result
        self.guard().reconcile(api, '8.8.4.4', 'record-id')
        self.assertEqual([c[0] for c in calls], ['GET', 'PATCH', 'GET'])
        self.assertEqual(calls[1][1], {'content': '8.8.4.4', 'proxied': False, 'ttl': 300})

    def test_false_success_is_rejected(self):
        current = self.record()
        current['proxied'] = True
        with self.assertRaises(RuntimeError):
            self.guard().reconcile(lambda *args: current, '8.8.4.4', 'record-id')

    def test_invalid_wan_never_mutates(self):
        for ip in ['127.0.0.1', '192.168.1.1', '::1', 'garbage', '<html>error</html>']:
            calls = []
            with self.subTest(ip=ip), self.assertRaises(ValueError):
                self.guard().reconcile(lambda *args: calls.append(args), ip, 'record-id')
            self.assertEqual(calls, [])

    def test_wrong_record_never_mutates(self):
        for key, value in [('id', 'other'), ('name', 'other.example'), ('type', 'AAAA')]:
            current = self.record()
            current[key] = value
            calls = []
            def api(method, body=None):
                calls.append(method)
                return current
            with self.subTest(key=key), self.assertRaises(RuntimeError):
                self.guard().reconcile(api, '8.8.4.4', 'record-id')
            self.assertEqual(calls, ['GET'])

    def test_auth_failure_is_not_green(self):
        def api(*args):
            raise RuntimeError('Cloudflare HTTP 403')
        with self.assertRaisesRegex(RuntimeError, '403'):
            self.guard().reconcile(api, '8.8.4.4', 'record-id')

    def test_malformed_record_is_rejected(self):
        with self.assertRaises(RuntimeError):
            self.guard().reconcile(lambda *args: {}, '8.8.4.4', 'record-id')


if __name__ == '__main__':
    unittest.main()
