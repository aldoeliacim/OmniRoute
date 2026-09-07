"""Native-identity reconciliation: real SQLite/files, fixture-only GET transport."""
import contextlib
import copy
import io
import json
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch
from urllib.parse import urlparse, parse_qs

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'payloads'))
import chill_latino_gate as g


class Reconciliation(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(dir=ROOT)
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.db = g.Store(self.root / 'state.sqlite3')
        self.addCleanup(lambda: self.db.close())
        self.old = str(self.root / "old's.mp4")
        self.current = str(self.root / 'current.mkv')
        Path(self.current).write_bytes(b'fixture, not media')
        self.record = {'id': 71, 'date': '2026-09-01T00:00:00Z',
                       'eventType': 'downloadFolderImported', 'episodeId': 11,
                       'seriesId': 22, 'data': {'importedPath': self.old, 'fileId': '30'}}
        self.entity = {'id': 11, 'seriesId': 22, 'episodeFileId': 31, 'hasFile': True}
        self.file = {'id': 31, 'seriesId': 22, 'path': self.current}
        self.records = [self.record]
        self.calls = []
        self.app = 'sonarr'
        self.db.queue(self.old, self.app)
        # Real ENOENT incident, no probe call is allowed.
        with patch.object(g, 'classify', side_effect=AssertionError('must not probe')):
            self.assertEqual(g.scan_pending(self.db, 1), 1)
        self.db.set_meta('cursor:sonarr', '2026-09-04T00:00:00+00:00')

    def get(self, url, key):
        self.calls.append(url)
        parsed = urlparse(url)
        if parsed.path == '/api/v3/history':
            q = parse_qs(parsed.query)
            size, page = int(q['pageSize'][0]), int(q['page'][0])
            return {'records': copy.deepcopy(self.records[(page-1)*size:page*size]),
                    'totalRecords': len(self.records)}
        if parsed.path in ('/api/v3/episode/11', '/api/v3/movie/11'):
            return copy.deepcopy(self.entity)
        if parsed.path in ('/api/v3/episodefile/31', '/api/v3/moviefile/31'):
            return copy.deepcopy(self.file)
        raise AssertionError('unexpected endpoint ' + url)

    def backfill(self, max_pages=10, page_size=100):
        self.assertTrue(hasattr(g, 'backfill_history'), 'missing exact history identity backfill')
        with patch.object(g, 'http_json', side_effect=self.get):
            return g.backfill_history(self.db, self.app, 'http://fixture', 'v3', 'fixture-key',
                                      max_pages=max_pages, page_size=page_size)

    def reconcile(self, limit=1):
        self.assertTrue(hasattr(g, 'reconcile_pending'), 'missing native reconciliation')
        with patch.object(g, 'http_json', side_effect=self.get):
            return g.reconcile_pending(self.db, limit,
                                       [(self.app, 'http://fixture', 'v3', 'fixture-key')])

    def jobs(self):
        return [tuple(r) for r in self.db.conn.execute('SELECT * FROM jobs ORDER BY path')]

    def outbox(self):
        return [tuple(r) for r in self.db.conn.execute('SELECT * FROM outbox ORDER BY id')]

    def assert_unresolved(self):
        before, notifications = self.jobs(), self.outbox()
        self.assertEqual(self.reconcile(), 1)
        self.assertEqual(self.jobs(), before)
        self.assertEqual(self.outbox(), notifications)
        self.assertEqual(self.db.conn.execute('SELECT count(*) FROM supersessions').fetchone()[0], 0)

    def test_additive_migration_keeps_legacy_rows_and_is_idempotent(self):
        legacy = self.root / 'legacy.sqlite3'
        with contextlib.closing(sqlite3.connect(legacy)) as c:
            c.executescript('''CREATE TABLE jobs(path TEXT PRIMARY KEY,origin TEXT NOT NULL,
                identity TEXT NOT NULL,checked TEXT,attempted INTEGER NOT NULL DEFAULT 0);
                CREATE TABLE meta(key TEXT PRIMARY KEY,value TEXT NOT NULL);
                CREATE TABLE outbox(id TEXT PRIMARY KEY,body TEXT NOT NULL,delivered INTEGER NOT NULL DEFAULT 0);
                INSERT INTO jobs VALUES ('/absent.mp4','sonarr','missing',NULL,99);
                INSERT INTO outbox VALUES ('evidence','exact old ERROR',1);
                INSERT INTO meta VALUES ('cursor:sonarr','unchanged');''')
        for _ in range(2):
            with contextlib.closing(g.Store(legacy)) as s:
                tables = {r[0] for r in s.conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
                self.assertIn('history_sources', tables, 'missing additive identity migration')
                self.assertIn('supersessions', tables)
                self.assertEqual(tuple(s.conn.execute('SELECT * FROM jobs').fetchone()),
                                 ('/absent.mp4','sonarr','missing',None,99))
                self.assertEqual(tuple(s.conn.execute('SELECT * FROM outbox').fetchone()),
                                 ('evidence','exact old ERROR',1))
                self.assertEqual(s.get_meta('cursor:sonarr'), 'unchanged')

    def test_backfill_exact_paths_only_no_queue_cursor_or_outbox_changes(self):
        self.records.append({**self.record, 'id': 72, 'data': {'importedPath': self.current}})
        before, notifications = self.jobs(), self.outbox()
        self.backfill()
        self.backfill()
        self.assertEqual(self.jobs(), before)
        self.assertEqual(self.outbox(), notifications)
        self.assertEqual(self.db.get_meta('cursor:sonarr'), '2026-09-04T00:00:00+00:00')
        rows = self.db.conn.execute('SELECT * FROM history_sources').fetchall()
        self.assertEqual(len(rows), 1)
        self.assertEqual(json.loads(rows[0]['record'])['id'], 71)

    def test_backfill_truncated_or_budget_exhausted_has_no_partial_write(self):
        self.records.append({**self.record, 'id': 72})
        self.assertTrue(hasattr(g, 'backfill_history'), 'missing backfill')
        with self.assertRaises(RuntimeError): self.backfill(max_pages=1, page_size=1)
        self.assertEqual(self.db.conn.execute('SELECT count(*) FROM history_sources').fetchone()[0], 0)
        with patch.object(g, 'http_json', return_value={'records': [self.record], 'totalRecords': 2}):
            with self.assertRaises(RuntimeError):
                g.backfill_history(self.db, self.app, 'http://fixture', 'v3', 'key')
        self.assertEqual(self.db.conn.execute('SELECT count(*) FROM history_sources').fetchone()[0], 0)

    def test_discovery_retains_native_history_record_without_resetting_cursor(self):
        self.db.set_meta('cursor:sonarr', '2026-08-01T00:00:00+00:00')
        with patch.object(g, 'http_json', side_effect=self.get):
            g.discover_history(self.db, self.app, 'http://fixture', 'v3', 'key')
        tables = {r[0] for r in self.db.conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        self.assertIn('history_sources', tables)
        self.assertEqual(json.loads(self.db.conn.execute('SELECT record FROM history_sources').fetchone()[0])['episodeId'], 11)

    def test_exact_episode_success_transaction_preserves_error_and_original_job(self):
        before, notifications = self.jobs(), self.outbox()
        self.backfill()
        self.assertEqual(self.reconcile(), 0)
        old = self.db.conn.execute('SELECT * FROM jobs WHERE path=?', (self.old,)).fetchone()
        self.assertEqual(tuple(old), before[0])
        successor = self.db.conn.execute('SELECT * FROM jobs WHERE path=?', (self.current,)).fetchone()
        self.assertIsNone(successor['checked'])
        self.assertEqual(successor['identity'], g.fingerprint(self.current))
        audit = self.db.conn.execute('SELECT * FROM supersessions').fetchone()
        self.assertEqual(audit['state'], 'SUPERSEDED')
        self.assertEqual(audit['successor_path'], self.current)
        self.assertEqual(json.loads(audit['evidence'])['sources'][0]['id'], 71)
        self.assertEqual(self.outbox(), notifications)
        self.assertEqual(self.reconcile(), 0)
        self.assertEqual(self.db.conn.execute('SELECT count(*) FROM supersessions').fetchone()[0], 1)
        seen = []
        self.assertEqual(g.scan_pending(self.db, 10, lambda p: (seen.append(p) or ('OK','fixture'))), 0)
        self.assertEqual(seen, [self.current])
        self.assertEqual(self.outbox(), notifications)

    def test_radarr_uses_exact_movie_and_current_moviefile(self):
        self.app = 'radarr'
        self.db.conn.execute("UPDATE jobs SET origin='radarr'")
        self.db.conn.commit()
        self.record.pop('episodeId'); self.record.pop('seriesId'); self.record['movieId'] = 11
        self.entity = {'id': 11, 'hasFile': True, 'movieFileId': 31,
                       'movieFile': {'id': 31, 'movieId': 11, 'path': self.current}}
        self.file = {'id': 31, 'movieId': 11, 'path': self.current}
        self.backfill()
        self.assertEqual(self.reconcile(), 0)
        self.assertTrue(any('movieIds=11' in u for u in self.calls))

    def test_missing_provenance_never_guesses_filename(self):
        self.assert_unresolved()
        self.assertEqual(self.calls, [])

    def test_wrong_or_missing_identity_is_not_superseded(self):
        for field, value in [('id', None), ('episodeId', None), ('episodeId', True),
                             ('seriesId', 0), ('eventType', 'grabbed')]:
            with self.subTest(field=field, value=value):
                self.record[field] = value
                self.backfill()
                self.assert_unresolved()
                self.db.conn.execute('DELETE FROM history_sources'); self.db.conn.commit()
                self.record.update(id=71, episodeId=11, seriesId=22, eventType='downloadFolderImported')

    def test_conflicting_entities_for_same_import_path_remain_unresolved(self):
        self.records.append({**self.record, 'id': 72, 'episodeId': 12})
        self.backfill(); self.assert_unresolved()

    def test_removed_history_or_changed_source_record_remains_error(self):
        self.backfill()
        self.records = []
        self.assert_unresolved()
        self.records = [{**self.record, 'data': {'importedPath': self.current, 'fileId': '30'}}]
        self.assert_unresolved()

    def test_wrong_entity_parent_file_id_or_file_parent_is_rejected(self):
        self.backfill()
        for obj, field, bad in [(self.entity, 'id', 99), (self.entity, 'seriesId', 99),
                                (self.entity, 'episodeFileId', 0), (self.file, 'id', 99),
                                (self.file, 'seriesId', 99)]:
            with self.subTest(field=field):
                original = obj[field]; obj[field] = bad
                self.assert_unresolved(); obj[field] = original

    def test_missing_current_file_or_existing_old_source_remains_error(self):
        self.backfill()
        Path(self.current).unlink(); self.assert_unresolved()
        Path(self.current).write_bytes(b'fixture')
        Path(self.old).write_bytes(b'original returned'); self.assert_unresolved()

    def test_same_path_and_relative_current_path_rejected(self):
        self.backfill()
        for path in [self.old, 'relative.mkv']:
            self.file['path'] = path; self.assert_unresolved()

    def test_current_metadata_race_and_filesystem_race_remain_unresolved(self):
        self.backfill()
        original = self.get
        reads = 0
        def racing(url, key):
            nonlocal reads
            result = original(url, key)
            if '/episode/11' in url:
                reads += 1
                if reads == 2:
                    result['hasFile'] = False
            return result
        with patch.object(g, 'http_json', side_effect=racing):
            self.assertEqual(g.reconcile_pending(self.db, 1, [(self.app,'http://fixture','v3','key')]), 1)
        self.assertEqual(self.db.conn.execute('SELECT detail FROM reconciliation_attempts ORDER BY id DESC LIMIT 1').fetchone()[0],
                         'current entity identity/file mismatch')
        self.assertEqual(self.db.conn.execute('SELECT count(*) FROM supersessions').fetchone()[0], 0)
        real = g.fingerprint
        reads = 0
        def change_after_check(path):
            nonlocal reads
            if path == self.current:
                reads += 1
                if reads == 2: Path(path).write_bytes(b'changed file size')
            return real(path)
        with patch.object(g, 'fingerprint', side_effect=change_after_check): self.assert_unresolved()

    def test_successor_insert_failure_rolls_back_supersession_then_retry_works(self):
        self.backfill()
        self.db.conn.execute("CREATE TRIGGER fail_job BEFORE INSERT ON jobs BEGIN SELECT RAISE(FAIL,'injected write failure'); END")
        self.assert_unresolved()
        self.db.conn.execute('DROP TRIGGER fail_job'); self.db.conn.commit()
        self.db.close(); self.db = g.Store(self.root / 'state.sqlite3')
        self.assertEqual(self.reconcile(), 0)
        self.assertEqual(self.db.conn.execute('SELECT count(*) FROM jobs').fetchone()[0], 2)

    def test_audit_failure_rolls_back_successor_insert(self):
        self.backfill()
        self.db.conn.execute("CREATE TRIGGER fail_audit BEFORE INSERT ON supersessions BEGIN SELECT RAISE(FAIL,'injected audit failure'); END")
        self.assert_unresolved()
        self.assertEqual(self.db.conn.execute('SELECT count(*) FROM jobs').fetchone()[0], 1)

    def test_existing_successor_and_delivered_notification_evidence_untouched(self):
        self.db.queue(self.current, 'manual')
        g.scan_pending(self.db, 1, lambda _: ('SIN_ESPANOL', 'fixture'))
        with self.db.conn:
            self.db.conn.execute('UPDATE outbox SET delivered=1 WHERE body LIKE ?', ('%SIN_ESPANOL%',))
        before, notifications = self.jobs(), self.outbox()
        self.backfill(); self.assertEqual(self.reconcile(), 0)
        self.assertEqual(self.jobs(), before)
        self.assertEqual(self.outbox(), notifications)
        self.db.queue(self.old, 'sonarr')
        self.assertEqual(g.scan_pending(self.db, 5, lambda _: self.fail('retired job probed')), 0)

    def test_retry_rotation_does_not_starve_later_reconciliation_candidates(self):
        self.backfill()
        other = str(self.root / 'another-old.mp4')
        self.db.queue(other, 'sonarr')
        # First failure has no current file; second candidate deliberately lacks provenance.
        Path(self.current).unlink()
        self.assertEqual(self.reconcile(limit=1), 1)
        self.assertEqual(self.reconcile(limit=1), 1)
        paths = [r[0] for r in self.db.conn.execute('SELECT path FROM reconciliation_attempts ORDER BY id')]
        self.assertEqual(paths, [self.old, other])

    def test_explicit_backfill_and_reconcile_cli_never_probe_discover_or_import_spool(self):
        before, notifications = self.jobs(), self.outbox()
        with patch.object(g, 'APPS', [(self.app, 'http://fixture', 'v3', '/fake/config')]), \
             patch.object(g, 'api_key', return_value='fixture-key'), \
             patch.object(g, 'http_json', side_effect=self.get), \
             patch.object(g, 'scan_pending', side_effect=AssertionError('no probes')), \
             patch.object(g, 'discover_manual', side_effect=AssertionError('no inventory')), \
             patch.object(g, 'discover_history', side_effect=AssertionError('no discovery')), \
             patch.object(g.Store, 'migrate_spool', side_effect=AssertionError('no spool import')):
            try:
                self.assertEqual(g.main(['backfill-history', '--state-dir', str(self.root)]), 0)
                self.assertEqual(self.jobs(), before)
                self.assertEqual(g.main(['reconcile', '--state-dir', str(self.root), '--max-files', '1']), 0)
            except SystemExit as e:
                self.fail(f'missing explicit reconciliation CLI: {e}')
        self.assertEqual(self.outbox(), notifications)
        self.assertEqual(self.db.get_meta('cursor:sonarr'), '2026-09-04T00:00:00+00:00')

    def test_new_source_evidence_reactivates_old_path_without_erasing_audit(self):
        self.backfill(); self.assertEqual(self.reconcile(), 0)
        self.records.append({**self.record, 'id': 72, 'episodeId': 12})
        self.backfill()
        self.assertEqual(g.scan_pending(self.db, 10, lambda _: ('OK','fixture')), 1,
                         'new ambiguous history must not inherit old retirement')
        self.assertEqual(self.reconcile(), 1)
        self.assertEqual(self.db.conn.execute('SELECT count(*) FROM supersessions').fetchone()[0], 1)

    def test_new_history_during_resolution_is_not_committed_under_old_evidence(self):
        self.backfill()
        original = self.get
        changed = False
        def race(url, key):
            nonlocal changed
            if '/episode/11' in url and not changed:
                changed = True
                with self.db.conn:
                    g.remember_history(self.db, self.app, {**self.record, 'id': 72, 'episodeId': 12})
            return original(url, key)
        with patch.object(g, 'http_json', side_effect=race):
            self.assertEqual(g.reconcile_pending(self.db, 1, [(self.app,'http://fixture','v3','key')]), 1)
        self.assertEqual(self.db.conn.execute('SELECT count(*) FROM supersessions').fetchone()[0], 0)

    def test_source_permission_failure_is_not_treated_as_missing(self):
        self.backfill()
        real_stat = g.os.stat
        def forbidden(path, *args, **kwargs):
            if path == self.old: raise PermissionError('fixture permission denied')
            return real_stat(path, *args, **kwargs)
        with patch.object(g.os, 'stat', side_effect=forbidden): self.assert_unresolved()

    def test_rediscovered_returned_source_is_active_without_erasing_audit(self):
        self.backfill(); self.assertEqual(self.reconcile(), 0)
        Path(self.old).write_bytes(b'returned new version')
        self.db.queue(self.old, 'manual')
        seen = []
        g.scan_pending(self.db, 10, lambda p: (seen.append(p) or ('OK','fixture')))
        self.assertIn(self.old, seen)
        self.assertEqual(self.db.conn.execute('SELECT count(*) FROM supersessions').fetchone()[0], 1)


class BacklogCLI(unittest.TestCase):
    def test_backlog_only_limits_attempts_no_discovery_config_spool_or_cursor_changes(self):
        with tempfile.TemporaryDirectory(dir=ROOT) as d:
            root = Path(d)
            with contextlib.closing(g.Store(root / 'state.sqlite3')) as s:
                for i in range(3): s.queue(str(root / f'{i}.mkv'), 'manual')
                s.set_meta('cursor:sonarr', 'preserved')
            (root / 'spool.txt').write_bytes(b'not to be imported')
            with patch.object(g, 'discover_history', side_effect=AssertionError('discovery forbidden')), \
                 patch.object(g, 'discover_manual', side_effect=AssertionError('inventory forbidden')), \
                 patch.object(g, 'api_key', side_effect=AssertionError('API config forbidden')), \
                 patch.object(g.Store, 'migrate_spool', side_effect=AssertionError('migration forbidden')):
                try: result = g.main(['backlog', '--state-dir', d, '--max-files', '2'])
                except SystemExit as e: self.fail(f'missing backlog command: {e}')
            self.assertEqual(result, 1)  # real missing fixture paths, no ffprobe invocation
            with contextlib.closing(g.Store(root / 'state.sqlite3')) as s:
                self.assertEqual(s.conn.execute('SELECT count(*) FROM jobs WHERE attempted>0').fetchone()[0], 2)
                self.assertEqual(s.conn.execute('SELECT count(*) FROM outbox').fetchone()[0], 2)
                self.assertEqual(s.get_meta('cursor:sonarr'), 'preserved')
            result = subprocess.run([sys.executable, '-B', str(ROOT/'payloads/chill_latino_gate.py'),
                                     'backlog', '--state-dir', d, '--max-files', '1'],
                                    capture_output=True, text=True)
            self.assertEqual(result.returncode, 1)
            self.assertIn('checked=1 probe_errors=1', result.stderr)
            with contextlib.closing(g.Store(root / 'state.sqlite3')) as s:
                self.assertEqual(s.conn.execute('SELECT count(*) FROM jobs WHERE attempted>0').fetchone()[0], 3)

    def test_backlog_missing_database_and_invalid_bounds_fail_without_initializing(self):
        with tempfile.TemporaryDirectory(dir=ROOT) as d:
            root = Path(d)/'missing'
            for cap in ('0', '-1', '1'):
                r = subprocess.run([sys.executable, '-B', str(ROOT/'payloads/chill_latino_gate.py'),
                                    'backlog', '--state-dir', str(root), '--max-files', cap],
                                   capture_output=True, text=True)
                self.assertNotEqual(r.returncode, 0)
                self.assertFalse(root.exists())
            self.assertIn('state DB missing', r.stderr)


if __name__ == '__main__':
    unittest.main()
