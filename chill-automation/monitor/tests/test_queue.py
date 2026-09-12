import contextlib
import importlib.util
import io
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
PAYLOAD = ROOT / 'payloads'
sys.path.insert(0, str(PAYLOAD))


def module():
    spec = importlib.util.spec_from_file_location('queue_gate', PAYLOAD / 'chill_latino_gate.py')
    assert spec is not None and spec.loader is not None
    result = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(result)
    return result


class ArtisanQueue(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(dir=ROOT)
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.gate = module()
        self.store = self.gate.Store(self.root / 'state.sqlite3')
        self.addCleanup(self.store.close)
        self.media = self.root / 'Movie (2026)'
        self.media.mkdir()
        self.path = self.media / 'Movie (2026).mkv'
        self.path.write_bytes(b'fixture')
        self.queue = self.root / 'queue.jsonl'

    def test_actionable_finding_is_durable_jsonl_with_external_id_and_backup(self):
        self.queue.write_text('previous queue bytes\n')
        self.store.activate_queue()
        self.store.queue(str(self.path), 'radarr')
        result = self.gate.scan_pending(
            self.store, 1, lambda _: ('SIN_ESPANOL', 'a:1 lang=eng'),
            queue=self.queue, resolver=lambda path, origin: {'tmdb': 12345, 'tvdb': None},
        )
        self.assertEqual(result, 0)
        row = json.loads(self.queue.read_text())
        self.assertEqual(row['path'], str(self.path))
        self.assertEqual(row['tmdb'], 12345)
        self.assertIsNone(row['tvdb'])
        self.assertEqual(row['status'], 'SIN_ESPANOL')
        self.assertTrue(row['fecha'].endswith('+00:00'))
        self.assertEqual(len(self.store.pending()), 1)
        self.assertEqual((self.root / 'queue.jsonl.bak').read_text(), 'previous queue bytes\n')
        self.assertEqual(self.queue.stat().st_mode & 0o777, 0o660)

        # An unchanged second projection neither duplicates nor overwrites the backup.
        before = self.queue.read_bytes()
        self.gate.scan_pending(self.store, 1, lambda _: ('SIN_ESPANOL', 'unused'), queue=self.queue)
        self.assertEqual(self.queue.read_bytes(), before)
        self.assertEqual((self.root / 'queue.jsonl.bak').read_text(), 'previous queue bytes\n')

    def test_silent_result_materialises_verified_empty_queue(self):
        self.store.activate_queue()
        self.store.queue(str(self.path), 'manual')
        self.assertEqual(self.gate.scan_pending(
            self.store, 1, lambda _: ('OK', 'spa'), queue=self.queue), 0)
        self.assertTrue(self.queue.exists())
        self.assertEqual(self.queue.read_bytes(), b'')
        self.assertEqual(self.store.conn.execute('SELECT count(*) FROM finding_queue').fetchone()[0], 0)

    def test_preexisting_backlog_is_baselined_not_reclassified_as_new(self):
        self.store.queue(str(self.path), 'manual')
        self.assertTrue(self.store.activate_queue())
        self.assertFalse(self.store.activate_queue())
        self.assertEqual(self.gate.scan_pending(
            self.store, 1, lambda _: ('SIN_ESPANOL', 'eng'), queue=self.queue), 0)
        self.assertEqual(self.queue.read_bytes(), b'')
        self.assertEqual(self.store.pending(), [])
        self.assertEqual(self.store.conn.execute('SELECT count(*) FROM finding_queue').fetchone()[0], 0)

    def test_suppressed_pre_cutover_outbox_is_retained_but_not_deliverable(self):
        item = 'f' * 64
        with self.store.conn:
            self.store.conn.execute('INSERT INTO outbox VALUES (?,?,0)', (item, 'historical finding'))
            self.store.conn.execute('INSERT INTO outbox_suppressions VALUES (?,?,?)',
                                    (item, 'pre-cutover backlog', '2026-09-12T00:00:00+00:00'))
        self.assertEqual(self.store.pending(), [])
        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            self.assertEqual(self.gate.main(['peek', '--state-dir', str(self.root)]), 0)
        self.assertEqual(json.loads(output.getvalue()), [])
        self.assertEqual(self.store.conn.execute(
            'SELECT delivered FROM outbox WHERE id=?', (item,)).fetchone()[0], 0)

    def test_resolver_uses_longest_arr_root_and_rejects_malformed_catalog(self):
        data = {
            'http://radarr/api/v3/movie': [
                {'path': str(self.root), 'tmdbId': 1},
                {'path': str(self.media), 'tmdbId': 12345},
            ],
            'http://sonarr/api/v3/series': [],
        }
        with patch.object(self.gate, 'http_json', side_effect=lambda url, key: data[url]):
            resolver = self.gate.ExternalIdResolver([
                ('radarr', 'http://radarr', 'v3', 'key'),
                ('sonarr', 'http://sonarr', 'v3', 'key'),
            ])
            self.assertEqual(resolver.resolve(str(self.path), 'radarr'), {'tmdb': 12345, 'tvdb': None})

        with patch.object(self.gate, 'http_json', return_value={'not': 'a list'}):
            resolver = self.gate.ExternalIdResolver([('radarr', 'http://radarr', 'v3', 'key')])
            with self.assertRaises(RuntimeError):
                resolver.resolve(str(self.path), 'radarr')


if __name__ == '__main__':
    unittest.main()
