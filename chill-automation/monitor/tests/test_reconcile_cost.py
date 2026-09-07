"""Fail-fast API cost gates; real SQLite/files, fixture-only HTTP boundary."""
import copy
import unittest
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.parse import urlparse, parse_qs
import test_reconciliation as fixtures

g = fixtures.g


class ReconcileCost(unittest.TestCase):
    def fixture(self, app):
        f = fixtures.Reconciliation('runTest')
        f.setUp()
        self.addCleanup(f.doCleanups)
        if app == 'radarr':
            f.app = app
            with f.db.conn:
                f.db.conn.execute("UPDATE jobs SET origin='radarr'")
            f.record.pop('episodeId')
            f.record.pop('seriesId')
            f.record['movieId'] = 11
            f.entity = {'id': 11, 'hasFile': True, 'movieFileId': 31}
            f.file = {'id': 31, 'movieId': 11, 'path': f.current}
        f.backfill()
        f.calls.clear()
        return f

    def run_reconcile(self, f, get):
        with patch.object(g, 'http_json', side_effect=get):
            return g.reconcile_pending(f.db, 1, [(f.app, 'http://fixture', 'v3', 'key')])

    def assert_preserved(self, f, before, outbox):
        self.assertEqual(f.jobs(), before)
        self.assertEqual(f.outbox(), outbox)
        self.assertEqual(f.db.conn.execute('SELECT count(*) FROM supersessions').fetchone()[0], 0)
        self.assertEqual(f.db.conn.execute('SELECT outcome FROM reconciliation_attempts').fetchone()[0], 'UNRESOLVED')

    def test_no_file_or_invalid_entity_uses_one_get_zero_history(self):
        for app in ('sonarr', 'radarr'):
            for change in ({'hasFile': False}, {'hasFile': None}, {'hasFile': 'true'}, {'id': 99}):
                with self.subTest(app=app, change=change):
                    f = self.fixture(app)
                    f.entity.update(change)
                    before, outbox = f.jobs(), f.outbox()
                    self.assertEqual(self.run_reconcile(f, f.get), 1)
                    self.assert_preserved(f, before, outbox)
                    self.assertEqual(len(f.calls), 1, f.calls)
                    self.assertNotIn('/history', f.calls[0])

    def test_deleted_entity_uses_one_get_zero_history(self):
        for app in ('sonarr', 'radarr'):
            with self.subTest(app=app):
                f = self.fixture(app)
                before, outbox = f.jobs(), f.outbox()
                route = '/episode/11' if app == 'sonarr' else '/movie/11'
                def get(url, key):
                    if route in url:
                        f.calls.append(url)
                        raise HTTPError(url, 404, 'fixture missing', {}, None)
                    return f.get(url, key)
                self.assertEqual(self.run_reconcile(f, get), 1)
                self.assert_preserved(f, before, outbox)
                self.assertEqual(len(f.calls), 1, f.calls)
                self.assertNotIn('/history', f.calls[0])

    def test_bad_file_owner_uses_two_gets_zero_history(self):
        for app in ('sonarr', 'radarr'):
            with self.subTest(app=app):
                f = self.fixture(app)
                f.file['seriesId' if app == 'sonarr' else 'movieId'] = 99
                before, outbox = f.jobs(), f.outbox()
                self.assertEqual(self.run_reconcile(f, f.get), 1)
                self.assert_preserved(f, before, outbox)
                self.assertEqual(len(f.calls), 2, f.calls)
                self.assertFalse(any('/history' in u for u in f.calls))

    def paginated_get(self, f, after_history=None):
        field = 'episodeId' if f.app == 'sonarr' else 'movieId'
        records = [f.record] + [dict(f.record, id=1000+i, **{field: 12},
                   data={'importedPath': str(f.root / ('unrelated-%s.mkv' % i))}) for i in range(200)]
        def get(url, key):
            p = urlparse(url)
            if p.path != '/api/v3/history':
                return f.get(url, key)
            f.calls.append(url)
            q = parse_qs(p.query)
            filtered = 'episodeId' in q or 'movieIds' in q
            rows = [f.record] if filtered else records
            page, size = int(q['page'][0]), int(q['pageSize'][0])
            result = {'records': copy.deepcopy(rows[(page-1)*size:page*size]), 'totalRecords': len(rows)}
            if filtered and after_history:
                after_history()
            return result
        return get

    def test_success_keeps_every_history_page_and_final_native_recheck(self):
        for app in ('sonarr', 'radarr'):
            with self.subTest(app=app):
                f = self.fixture(app)
                self.assertEqual(self.run_reconcile(f, self.paginated_get(f)), 0)
                paths = [urlparse(u).path.rsplit('/', 2)[-2] for u in f.calls]
                entity, file = ('episode', 'episodefile') if app == 'sonarr' else ('movie', 'moviefile')
                self.assertEqual(paths, [entity, file, 'v3', 'v3', 'v3', 'v3', entity, file])
                queries = [parse_qs(urlparse(u).query) for u in f.calls if '/history?' in u]
                self.assertEqual([q['page'][0] for q in queries], ['1', '2', '3', '1'])
                self.assertIn('episodeId' if app == 'sonarr' else 'movieIds', queries[-1])
                self.assertEqual(f.db.conn.execute('SELECT count(*) FROM supersessions').fetchone()[0], 1)

    def test_change_during_history_still_fails_final_native_recheck(self):
        for app in ('sonarr', 'radarr'):
            with self.subTest(app=app):
                f = self.fixture(app)
                before, outbox = f.jobs(), f.outbox()
                def change():
                    f.entity['hasFile'] = False
                self.assertEqual(self.run_reconcile(f, self.paginated_get(f, change)), 1)
                self.assert_preserved(f, before, outbox)
                self.assertEqual(len(f.calls), 7, f.calls)

    def test_job_aba_during_history_still_fails_generation_recheck(self):
        f = self.fixture('sonarr')
        before, outbox = f.jobs(), f.outbox()
        def change():
            with f.db.conn:
                f.db.conn.execute("UPDATE jobs SET identity='other' WHERE path=?", (f.old,))
                f.db.conn.execute("UPDATE jobs SET identity='missing' WHERE path=?", (f.old,))
        self.assertEqual(self.run_reconcile(f, self.paginated_get(f, change)), 1)
        self.assert_preserved(f, before, outbox)
        self.assertIn('generation', f.db.conn.execute('SELECT detail FROM reconciliation_attempts').fetchone()[0])


if __name__ == '__main__':
    unittest.main()
