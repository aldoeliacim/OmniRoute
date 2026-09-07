"""Independent adversarial review; fixtures only, never production/network."""
import contextlib
import copy
import sqlite3
import unittest
from unittest.mock import patch
from urllib.parse import urlparse, parse_qs
import test_reconciliation as fixtures

g = fixtures.g


class IndependentReview(unittest.TestCase):
    def setUp(self):
        self.f = fixtures.Reconciliation('runTest')
        self.f.setUp()
        self.addCleanup(self.f.doCleanups)

    def filtered_get(self, url, key):
        f = self.f
        parsed = urlparse(url)
        if parsed.path != '/api/v3/history':
            return f.get(url, key)
        f.calls.append(url)
        q = parse_qs(parsed.query)
        records = f.records
        for param, field in [('episodeId', 'episodeId'), ('movieIds', 'movieId')]:
            if param in q:
                records = [r for r in records if r.get(field) == int(q[param][0])]
        page, size = int(q['page'][0]), int(q['pageSize'][0])
        return {'records': copy.deepcopy(records[(page-1)*size:page*size]),
                'totalRecords': len(records)}

    def assert_preserved(self, jobs, outbox):
        self.assertEqual(self.f.jobs(), jobs)
        self.assertEqual(self.f.outbox(), outbox)
        self.assertEqual(self.f.db.conn.execute('SELECT count(*) FROM supersessions').fetchone()[0], 0)

    def assert_new_ambiguity_rejected(self):
        f = self.f
        f.backfill()
        field = 'episodeId' if f.app == 'sonarr' else 'movieId'
        # API is STABLE throughout reconciliation. New evidence existed before
        # invocation, but after the previous explicit backfill. Not a TOCTOU race.
        f.records.append({**f.record, 'id': 72, field: 12})
        jobs, outbox = f.jobs(), f.outbox()
        with patch.object(g, 'http_json', side_effect=self.filtered_get):
            result = g.reconcile_pending(f.db, 1, [(f.app, 'http://fixture', 'v3', 'key')])
        actual = f.db.conn.execute('SELECT count(*) FROM supersessions').fetchone()[0]
        self.assertEqual(result, 1, f'false retirement: result={result}, supersessions={actual}')
        self.assert_preserved(jobs, outbox)

    def test_sonarr_unstored_same_path_other_episode_blocks_retirement(self):
        self.assert_new_ambiguity_rejected()

    def test_radarr_unstored_same_path_other_movie_blocks_retirement(self):
        f = self.f
        f.app = 'radarr'
        with f.db.conn:
            f.db.conn.execute("UPDATE jobs SET origin='radarr'")
        f.record.pop('episodeId'); f.record.pop('seriesId'); f.record['movieId'] = 11
        f.entity = {'id': 11, 'hasFile': True, 'movieFileId': 31,
                    'movieFile': {'id': 31, 'movieId': 11, 'path': f.current}}
        f.file = {'id': 31, 'movieId': 11, 'path': f.current}
        self.assert_new_ambiguity_rejected()

    def test_repeated_history_page_cannot_authorize_partial_backfill(self):
        f = self.f
        # A cardinality-correct offset walk repeats the first ID at an equal
        # timestamp. A real second entity at this path may have been skipped.
        response = {'records': [f.record], 'totalRecords': 2}
        with patch.object(g, 'http_json', return_value=response):
            with self.assertRaisesRegex(RuntimeError, 'duplicate'):
                g.backfill_history(f.db, f.app, 'http://fixture', 'v3', 'key',
                                   max_pages=2, page_size=1)
        self.assertEqual(f.db.conn.execute('SELECT count(*) FROM history_sources').fetchone()[0], 0)

    def test_duplicate_conflicting_id_in_one_page_aborts_backfill(self):
        f = self.f
        f.records.append({**f.record, 'episodeId': 12})
        with self.assertRaisesRegex(RuntimeError, 'duplicate'):
            f.backfill()
        self.assertEqual(f.db.conn.execute('SELECT count(*) FROM history_sources').fetchone()[0], 0)

    def test_additive_schema_failure_is_atomic_and_retryable(self):
        f = self.f
        db = f.root / 'migration.sqlite3'
        with contextlib.closing(sqlite3.connect(db)) as c:
            c.executescript('''CREATE TABLE jobs(path TEXT PRIMARY KEY,origin TEXT NOT NULL,
                identity TEXT NOT NULL,checked TEXT,attempted INTEGER NOT NULL DEFAULT 0);
                CREATE TABLE meta(key TEXT PRIMARY KEY,value TEXT NOT NULL);
                CREATE TABLE outbox(id TEXT PRIMARY KEY,body TEXT NOT NULL,delivered INTEGER NOT NULL DEFAULT 0);
                INSERT INTO jobs VALUES ('/absent','sonarr','missing',NULL,99);
                INSERT INTO outbox VALUES ('evidence','ERROR original',1);''')
            before = c.execute('SELECT name,sql FROM sqlite_master ORDER BY name').fetchall()
        connect = sqlite3.connect
        def denied_connect(*args, **kwargs):
            c = connect(*args, **kwargs)
            def authorize(action, first, second, database, source):
                if action == sqlite3.SQLITE_CREATE_TABLE and first == 'supersessions':
                    return sqlite3.SQLITE_DENY
                return sqlite3.SQLITE_OK
            c.set_authorizer(authorize)
            return c
        with patch.object(g.sqlite3, 'connect', side_effect=denied_connect):
            with self.assertRaises(sqlite3.DatabaseError):
                g.Store(db)
        with contextlib.closing(connect(db)) as c:
            after = c.execute('SELECT name,sql FROM sqlite_master ORDER BY name').fetchall()
            self.assertEqual(after, before, 'migration persisted partial DDL after failure')
        with contextlib.closing(g.Store(db)) as store:
            self.assertEqual(store.conn.execute('PRAGMA integrity_check').fetchone()[0], 'ok')
            self.assertEqual(tuple(store.conn.execute('SELECT * FROM jobs').fetchone()),
                             ('/absent', 'sonarr', 'missing', None, 99))
            self.assertEqual(tuple(store.conn.execute('SELECT * FROM outbox').fetchone()),
                             ('evidence', 'ERROR original', 1))

    def test_success_attempt_failure_rolls_back_successor_and_supersession(self):
        f = self.f
        f.backfill()
        f.db.conn.execute("""CREATE TRIGGER fail_success BEFORE INSERT ON reconciliation_attempts
            WHEN NEW.outcome='SUPERSEDED' BEGIN SELECT RAISE(FAIL,'injected'); END""")
        f.assert_unresolved()
        self.assertEqual(f.db.conn.execute('SELECT outcome FROM reconciliation_attempts').fetchone()[0], 'UNRESOLVED')

    def test_external_source_writer_during_resolution_is_detected(self):
        f = self.f
        f.backfill()
        original = self.filtered_get
        changed = False
        def racing(url, key):
            nonlocal changed
            if '/episode/11' in url and not changed:
                changed = True
                with contextlib.closing(g.Store(f.root / 'state.sqlite3')) as writer:
                    with writer.conn:
                        g.remember_history(writer, f.app, {**f.record, 'id': 72, 'episodeId': 12})
            return original(url, key)
        jobs, outbox = f.jobs(), f.outbox()
        with patch.object(g, 'http_json', side_effect=racing):
            self.assertEqual(g.reconcile_pending(f.db, 1, [(f.app, 'http://fixture', 'v3', 'key')]), 1)
        self.assert_preserved(jobs, outbox)

    def test_backfill_insert_failure_rolls_back_all_new_sources(self):
        f = self.f
        f.records.append({**f.record, 'id': 72})
        f.db.conn.execute("""CREATE TRIGGER fail_second BEFORE INSERT ON history_sources
            WHEN (SELECT count(*) FROM history_sources)>0 BEGIN SELECT RAISE(FAIL,'injected'); END""")
        with self.assertRaises(sqlite3.DatabaseError):
            f.backfill()
        self.assertEqual(f.db.conn.execute('SELECT count(*) FROM history_sources').fetchone()[0], 0)

    def test_existing_changed_successor_rolls_back_on_audit_failure(self):
        f = self.f
        f.db.queue(f.current, 'manual')
        g.scan_pending(f.db, 1, lambda _: ('SIN_ESPANOL', 'fixture'))
        fixtures.Path(f.current).write_bytes(b'changed successor fixture size')
        f.backfill()
        f.db.conn.execute("CREATE TRIGGER fail_audit BEFORE INSERT ON supersessions BEGIN SELECT RAISE(FAIL,'injected'); END")
        f.assert_unresolved()

    def test_every_maintenance_cli_honors_existing_scan_lock(self):
        f = self.f
        with (f.root / 'scan.lock').open('a') as lock:
            g.fcntl.flock(lock, g.fcntl.LOCK_EX | g.fcntl.LOCK_NB)
            with patch.object(g, 'api_key', side_effect=AssertionError('API config forbidden')), \
                 patch.object(g, 'scan_pending', side_effect=AssertionError('probe forbidden')):
                for command in ('backfill-history', 'reconcile', 'backlog'):
                    with self.subTest(command=command), self.assertRaises(BlockingIOError):
                        g.main([command, '--state-dir', str(f.root), '--max-files', '1'])

    def test_source_count_changes_only_on_new_immutable_snapshot(self):
        f = self.f
        f.backfill()
        self.assertEqual(f.reconcile(), 0)
        f.backfill()  # An exact duplicate must not reactivate work.
        self.assertEqual(f.db.conn.execute('SELECT count(*) FROM history_sources').fetchone()[0], 1)
        self.assertEqual(f.reconcile(), 0)
        f.records.append({**f.record, 'id': 72})
        f.backfill()  # Same owner, new source creates a distinct retirement generation.
        self.assertEqual(f.reconcile(), 0)
        self.assertEqual([r[0] for r in f.db.conn.execute('SELECT source_count FROM supersessions ORDER BY source_count')], [1, 2])

    def test_live_history_other_path_does_not_block_valid_source(self):
        f = self.f
        f.backfill()
        f.records.append({**f.record, 'id': 72, 'episodeId': 12,
                          'data': {'importedPath': str(f.root / 'unrelated.mkv'), 'fileId': '99'}})
        with patch.object(g, 'http_json', side_effect=self.filtered_get):
            self.assertEqual(g.reconcile_pending(f.db, 1, [(f.app, 'http://fixture', 'v3', 'key')]), 0)


if __name__ == '__main__':
    unittest.main()
