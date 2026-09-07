import json
import pathlib
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from types import SimpleNamespace
import test_gc as safety

gc = safety.gc


class EndpointTests(unittest.TestCase):
    def setUp(self):
        self.routes = {}; self.posts = []
        routes, posts = self.routes, self.posts
        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args): pass
            def do_GET(self):
                value = routes.get(self.path, None)
                self.send_response(200 if value is not None else 503); self.end_headers()
                self.wfile.write(json.dumps(value).encode())
            def do_POST(self):
                posts.append((self.path, self.rfile.read(int(self.headers['Content-Length'])).decode()))
                self.send_response(200); self.end_headers()
        self.server = ThreadingHTTPServer(('127.0.0.1',0), Handler)
        thread = threading.Thread(target=self.server.serve_forever,daemon=True); thread.start()
        self.addCleanup(self.server.server_close); self.addCleanup(self.server.shutdown)
        self.base = f'http://127.0.0.1:{self.server.server_port}'
    def test_current_episode_identity_not_historical_path_is_resolved(self):
        self.assertTrue(hasattr(gc, 'Arr'), 'current-file Arr resolver missing')
        self.routes['/history?page=1&pageSize=500&eventType=3'] = dict(totalRecords=1, records=[
            dict(eventType='downloadFolderImported',downloadId='a'*40,episodeId=2,
                 data=dict(droppedPath='/downloads/qbt/a.mkv', importedPath='/old/name.mkv'))])
        self.routes['/episode/2'] = dict(episodeFileId=9)
        self.routes['/episodefile/9'] = dict(id=9,path='/chill/shows/renamed.mkv',size=8)
        arr = gc.Arr(gc.HTTP(self.base), 'sonarr')
        self.assertEqual(arr.proofs('a'*40)['/downloads/qbt/a.mkv'],
                         dict(file_id=9,path='/chill/shows/renamed.mkv',size=8))
    def test_arr_outage_raises_instead_of_partial_proof(self):
        self.assertTrue(hasattr(gc, 'Arr'), 'current-file Arr resolver missing')
        with self.assertRaises(Exception):
            gc.Arr(gc.HTTP(self.base), 'sonarr').proofs('a'*40)
    def test_history_truncation_rejected(self):
        self.assertTrue(hasattr(gc, 'Arr'), 'paginated proof resolver missing')
        self.routes['/history?page=1&pageSize=500&eventType=3'] = dict(totalRecords=1, records=[])
        with self.assertRaises(RuntimeError):
            gc.Arr(gc.HTTP(self.base),'sonarr').proofs('a'*40)


class PlanningTests(unittest.TestCase):
    setUp = safety.SafetyTests.setUp
    def test_dry_run_is_default_and_never_posts(self):
        owner = self
        class Client:
            def get(self, endpoint, **query):
                return {'app/preferences': owner.prefs, 'torrents/properties': owner.props,
                        'torrents/files': owner.files, 'torrents/info': [owner.t]}[endpoint]
            def post(self, *args, **kwargs):
                raise AssertionError('planner posted a mutation')
        class Arr:
            def proofs(self, h): return owner.proofs
        collector = gc.Collector(Client(), [Arr()], self.guard, self.root/'manifest.jsonl',
            self.policy, disk=lambda p: SimpleNamespace(used=90, total=100, free=10))
        self.assertEqual(collector.run(), 0)
        self.assertTrue(self.src.exists())
        self.assertFalse((self.root/'manifest.jsonl').exists())


class MountTests(unittest.TestCase):
    def test_plain_directory_is_not_a_mount(self):
        self.assertTrue(hasattr(gc,'MountGuard'), 'mount identity guard missing')
        with tempfile.TemporaryDirectory() as d:
            with self.assertRaises(RuntimeError): gc.MountGuard(d,'scratch/downloads').check()


if __name__=='__main__': unittest.main(verbosity=2)
