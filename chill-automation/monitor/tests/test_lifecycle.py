"""B4 replay and generation boundary gates. Only local SQLite/files and fake GETs."""
import contextlib
import copy
from pathlib import Path
import sqlite3
import subprocess
import sys
import unittest
from unittest.mock import patch
import test_reconciliation as fixtures

g = fixtures.g
ROOT = fixtures.ROOT


class Lifecycle(unittest.TestCase):
    def fixture(self, app='sonarr'):
        f = fixtures.Reconciliation('runTest')
        f.setUp()
        self.addCleanup(f.doCleanups)
        with f.db.conn:
            f.db.conn.execute('INSERT INTO outbox VALUES (?,?,1)', ('d'*64, 'delivered fixture evidence'))
        if app == 'radarr':
            f.app = app
            with f.db.conn:
                f.db.conn.execute("UPDATE jobs SET origin='radarr'")
            f.record.pop('episodeId'); f.record.pop('seriesId'); f.record['movieId'] = 11
            f.entity = {'id': 11, 'hasFile': True, 'movieFileId': 31}
            f.file = {'id': 31, 'movieId': 11, 'path': f.current}
        return f

    def generation(self, f, path=None):
        return f.db.conn.execute('SELECT generation FROM job_generations WHERE path=?',
                                 (path or f.old,)).fetchone()[0]

    def audit(self, f):
        return [tuple(r) for r in f.db.conn.execute('SELECT * FROM supersessions ORDER BY created')]

    def cycle(self, f):
        Path(f.old).write_bytes(b'returned file, new filesystem epoch')
        f.db.queue(f.old, f.app)
        Path(f.old).unlink()
        f.db.queue(f.old, f.app)

    def test_returned_then_missing_path_cannot_inherit_old_retirement(self):
        # Original independent test_review_aba.py replay, expanded to never-probed
        # returns and both apps. No checked/attempted heuristic can pass this matrix.
        for app in ('sonarr', 'radarr'):
            for probed in (False, True):
                with self.subTest(app=app, probed=probed):
                    f = self.fixture(app)
                    f.backfill()
                    self.assertEqual(f.reconcile(), 0)
                    self.assertEqual(g.scan_pending(f.db, 10, lambda _: ('OK', 'fixture successor')), 0)
                    audit, outbox = self.audit(f), f.outbox()
                    Path(f.old).write_bytes(b'returned file, new filesystem epoch')
                    f.db.queue(f.old, app)
                    if probed:
                        seen = []
                        self.assertEqual(g.scan_pending(f.db, 10, lambda p: (seen.append(p) or ('OK', 'fixture'))), 0)
                        self.assertIn(f.old, seen)
                    Path(f.old).unlink()
                    f.db.queue(f.old, app)
                    f.db.close(); f.db = g.Store(f.root / 'state.sqlite3')
                    f.file['path'] = f.old
                    f.calls.clear()
                    self.assertEqual(f.reconcile(), 1,
                                     'new missing epoch silently reused old supersession')
                    self.assertTrue(any('/episode/' in u or '/movie/' in u for u in f.calls))
                    # Exercise the real backlog CLI too: it must attempt missing
                    # work, not report a successful suppressed/empty batch.
                    result = subprocess.run([sys.executable, '-B', str(ROOT/'payloads/chill_latino_gate.py'),
                                             'backlog', '--state-dir', str(f.root), '--max-files', '10'],
                                            capture_output=True, text=True)
                    self.assertEqual(result.returncode, 1, result.stderr)
                    self.assertEqual(self.audit(f), audit)
                    self.assertEqual(f.outbox(), outbox)  # original stable ERROR ID/body unchanged

    def test_same_sources_can_authorize_new_generation_without_overwriting_audit(self):
        f = self.fixture()
        f.backfill(); self.assertEqual(f.reconcile(), 0)
        original, outbox = self.audit(f), f.outbox()
        for expected in (2, 4):
            self.cycle(f)
            self.assertEqual(self.generation(f), expected)
            self.assertEqual(f.reconcile(), 0)
        self.assertEqual(self.audit(f)[:1], original)
        self.assertEqual([r[0] for r in f.db.conn.execute(
            'SELECT source_generation FROM supersessions ORDER BY created')], [0, 2, 4])
        self.assertEqual(f.outbox(), outbox)

    def test_actual_origin_and_identity_update_cycles_cannot_restore_retirement(self):
        for field, middle in (('origin', 'manual'), ('identity', 'different-fingerprint')):
            with self.subTest(field=field):
                f = self.fixture()
                f.backfill(); self.assertEqual(f.reconcile(), 0)
                before, audit = f.jobs(), self.audit(f)
                old = 'sonarr' if field == 'origin' else 'missing'
                # Exercise actual writes, including the origin-only boundary.
                # Queue deliberately retains first origin for an unchanged identity.
                with f.db.conn:
                    f.db.conn.execute(f'UPDATE jobs SET {field}=? WHERE path=?', (middle, f.old))
                    f.db.conn.execute(f'UPDATE jobs SET {field}=? WHERE path=?', (old, f.old))
                self.assertEqual(f.jobs(), before)
                f.file['path'] = f.old
                self.assertEqual(f.reconcile(), 1, f'{field} ABA reused retirement')
                self.assertEqual(self.generation(f), 2)
                self.assertEqual(self.audit(f), audit)

    def test_unchanged_queue_backfill_and_probe_bookkeeping_do_not_advance_generation(self):
        f = self.fixture()
        f.backfill(); self.assertEqual(f.reconcile(), 0)
        generation, jobs, audit = self.generation(f), f.jobs(), self.audit(f)
        changes = f.db.conn.total_changes
        for origin in ('sonarr', 'manual', 'sonarr'):
            f.db.queue(f.old, origin)
        self.assertEqual(f.db.conn.total_changes, changes, 'unchanged queue rewrites rows')
        self.assertEqual(f.jobs(), jobs)
        f.backfill()
        with f.db.conn:
            f.db.conn.execute('UPDATE jobs SET attempted=attempted+1 WHERE path=?', (f.old,))
            f.db.conn.execute('UPDATE jobs SET identity=identity,origin=origin,checked=checked WHERE path=?', (f.old,))
        f.db.close(); f.db = g.Store(f.root / 'state.sqlite3')
        self.assertEqual(self.generation(f), generation)
        f.calls.clear(); self.assertEqual(f.reconcile(), 0)
        self.assertEqual(f.calls, [])
        self.assertEqual(self.audit(f), audit)

    def test_probe_identity_update_without_queue_advances_generation(self):
        f = self.fixture()
        self.assertEqual(self.generation(f), 0)
        Path(f.old).write_bytes(b'returned without discovery')
        self.assertEqual(g.scan_pending(f.db, 1, lambda _: ('OK', 'fixture')), 0)
        self.assertEqual(self.generation(f), 1)
        Path(f.old).unlink(); f.db.queue(f.old, f.app)
        self.assertEqual(self.generation(f), 2)

    def test_successor_upsert_generation_commits_or_rolls_back_with_audit(self):
        for failure in (False, True):
            with self.subTest(failure=failure):
                f = self.fixture()
                Path(f.current).unlink(); f.db.queue(f.current, 'manual')
                Path(f.current).write_bytes(b'new successor version')
                f.backfill()
                jobs, outbox = f.jobs(), f.outbox()
                if failure:
                    f.db.conn.execute("CREATE TRIGGER fail_audit BEFORE INSERT ON supersessions BEGIN SELECT RAISE(FAIL,'injected'); END")
                self.assertEqual(f.reconcile(), int(failure))
                self.assertEqual(self.generation(f, f.current), 0 if failure else 1)
                self.assertEqual(f.outbox(), outbox)
                if failure:
                    self.assertEqual(f.jobs(), jobs)
                    self.assertEqual(self.audit(f), [])

    def test_source_aba_during_native_get_is_rejected_even_when_job_fields_match(self):
        f = self.fixture()
        f.backfill()
        before, outbox = f.jobs(), f.outbox()
        original = f.get
        changed = False
        def racing(url, key):
            nonlocal changed
            if '/episode/11' in url and not changed:
                changed = True
                with contextlib.closing(g.Store(f.root/'state.sqlite3')) as writer:
                    Path(f.old).write_bytes(b'appeared during metadata GET')
                    writer.queue(f.old, f.app)
                    Path(f.old).unlink(); writer.queue(f.old, f.app)
            return original(url, key)
        with patch.object(g, 'http_json', side_effect=racing):
            self.assertEqual(g.reconcile_pending(f.db, 1, [(f.app, 'http://fixture', 'v3', 'key')]), 1)
        self.assertEqual(f.jobs(), before)
        self.assertEqual(f.outbox(), outbox)
        self.assertEqual(self.audit(f), [])
        self.assertIn('generation', f.db.conn.execute(
            'SELECT detail FROM reconciliation_attempts ORDER BY id DESC LIMIT 1').fetchone()[0])

    def test_delete_reinsert_does_not_reuse_generation(self):
        f = self.fixture()
        f.backfill(); self.assertEqual(f.reconcile(), 0)
        with f.db.conn:
            f.db.conn.execute('DELETE FROM jobs WHERE path=?', (f.old,))
        f.db.queue(f.old, f.app)
        f.file['path'] = f.old
        self.assertEqual(f.reconcile(), 1)
        self.assertEqual(self.generation(f), 1)


class GenerationMigration(unittest.TestCase):
    def test_intermediate_supersession_schema_is_refused_atomically(self):
        with fixtures.tempfile.TemporaryDirectory(dir=ROOT) as d:
            path = Path(d)/'state.sqlite3'
            with contextlib.closing(sqlite3.connect(path)) as c:
                c.executescript('''CREATE TABLE jobs(path TEXT PRIMARY KEY,origin TEXT NOT NULL,
                    identity TEXT NOT NULL,checked TEXT,attempted INTEGER NOT NULL DEFAULT 0);
                    CREATE TABLE supersessions(path TEXT NOT NULL,source_identity TEXT NOT NULL,
                    app TEXT NOT NULL,source_count INTEGER NOT NULL,state TEXT NOT NULL,
                    successor_path TEXT NOT NULL,successor_identity TEXT NOT NULL,
                    source_job TEXT NOT NULL,evidence TEXT NOT NULL,created INTEGER NOT NULL,
                    PRIMARY KEY(path,source_identity,app,source_count));''')
                before = c.execute('SELECT name,sql FROM sqlite_master ORDER BY name').fetchall()
            with self.assertRaises(sqlite3.DatabaseError):
                with contextlib.closing(g.Store(path)):
                    pass
            with contextlib.closing(sqlite3.connect(path)) as c:
                self.assertEqual(c.execute('SELECT name,sql FROM sqlite_master ORDER BY name').fetchall(), before)

    def test_actual_baseline_migration_failure_rolls_back_schema_seed_and_evidence(self):
        # Literal original jobs/meta/outbox schema, not an intermediate draft DB.
        # Packaging verification also exercises Store from the pinned baseline.
        for failure in ('seed', 'trigger', 'commit', None):
            with self.subTest(failure=failure), fixtures.tempfile.TemporaryDirectory(dir=ROOT) as d:
                path = Path(d)/'state.sqlite3'
                connect = sqlite3.connect
                with contextlib.closing(connect(path)) as c:
                    c.executescript('''CREATE TABLE meta (key TEXT PRIMARY KEY, value TEXT NOT NULL);
                        CREATE TABLE jobs (path TEXT PRIMARY KEY, origin TEXT NOT NULL,
                            identity TEXT NOT NULL, checked TEXT, attempted INTEGER NOT NULL DEFAULT 0);
                        CREATE TABLE outbox (id TEXT PRIMARY KEY, body TEXT NOT NULL, delivered INTEGER NOT NULL DEFAULT 0);
                        INSERT INTO jobs VALUES ('/absent','sonarr','missing',NULL,99);
                        INSERT INTO jobs VALUES ('/checked','manual','fingerprint','fingerprint',101);
                        INSERT INTO outbox VALUES ('pending','ERROR original\nñ',0);
                        INSERT INTO outbox VALUES ('delivered','immutable delivered body',1);
                        INSERT INTO meta VALUES ('cursor:sonarr','unchanged');''')
                    before_schema = c.execute('SELECT type,name,tbl_name,sql FROM sqlite_master ORDER BY name').fetchall()
                    before = {t: c.execute(f'SELECT * FROM {t} ORDER BY 1').fetchall() for t in ('jobs','meta','outbox')}
                def denied_connect(*args, **kwargs):
                    c = connect(*args, **kwargs)
                    def authorize(action, first, second, database, source):
                        denied = ((failure == 'seed' and action == sqlite3.SQLITE_INSERT and first == 'job_generations')
                                  or (failure == 'trigger' and action == sqlite3.SQLITE_CREATE_TRIGGER and first == 'jobs_generation_update')
                                  or (failure == 'commit' and action == sqlite3.SQLITE_TRANSACTION and first == 'COMMIT'))
                        return sqlite3.SQLITE_DENY if denied else sqlite3.SQLITE_OK
                    c.set_authorizer(authorize)
                    return c
                if failure:
                    with patch.object(g.sqlite3, 'connect', side_effect=denied_connect):
                        with self.assertRaises(sqlite3.DatabaseError):
                            with contextlib.closing(g.Store(path)):
                                pass
                    with contextlib.closing(connect(path)) as c:
                        self.assertEqual(c.execute('SELECT type,name,tbl_name,sql FROM sqlite_master ORDER BY name').fetchall(), before_schema)
                        for t in before:
                            self.assertEqual(c.execute(f'SELECT * FROM {t} ORDER BY 1').fetchall(), before[t])
                for _ in range(2):
                    with contextlib.closing(g.Store(path)) as store:
                        for t in before:
                            self.assertEqual([tuple(r) for r in store.conn.execute(f'SELECT * FROM {t} ORDER BY 1')], before[t])
                        self.assertEqual([tuple(r) for r in store.conn.execute('SELECT * FROM job_generations ORDER BY path')],
                                         [('/absent', 0), ('/checked', 0)])
                        self.assertEqual(store.conn.execute('PRAGMA integrity_check').fetchone()[0], 'ok')


if __name__ == '__main__':
    unittest.main()
