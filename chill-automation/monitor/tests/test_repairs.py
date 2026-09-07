import contextlib
import importlib.util
import io
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from datetime import datetime, timezone
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
PAYLOAD = ROOT/'payloads'
sys.path.insert(0,str(PAYLOAD))
# Until implemented these explicit availability assertions fail rather than import errors.
def module(name):
    path=PAYLOAD/(name+'.py')
    assert path.exists(), f'missing staged implementation: {path.name}'
    spec=importlib.util.spec_from_file_location(name,path)
    m=importlib.util.module_from_spec(spec); spec.loader.exec_module(m)
    return m

class Scanner(unittest.TestCase):
    def setUp(self):
        self.t=tempfile.TemporaryDirectory(dir=ROOT); self.addCleanup(self.t.cleanup)
        self.root=Path(self.t.name)
        self.g=module('chill_latino_gate')
        self.db=self.g.Store(self.root/'state.sqlite3'); self.addCleanup(lambda: self.db.close())
        self.media=self.root/'media'; self.media.mkdir()
    def file(self,name='a.mkv'):
        p=self.media/name; p.write_bytes(b'fixture'); return p
    def probe(self,p): return ('SIN_ESPANOL','eng')
    def test_max400_durable_backlog_survives_restart(self):
        for n in range(403): self.db.queue(str(self.file(f'{n:04d}.mkv')),'manual')
        self.g.scan_pending(self.db,400,self.probe)
        self.assertEqual(len(self.db.pending(1000)),400)
        self.db.close(); self.db=self.g.Store(self.root/'state.sqlite3')
        self.g.scan_pending(self.db,400,self.probe)
        self.assertEqual(len(self.db.pending(1000)),403)
    def test_same_path_replacement_with_old_mtime_is_new_work(self):
        p=self.file(); old=p.stat().st_mtime_ns
        self.g.discover_manual(self.db,[str(self.media)])
        self.g.scan_pending(self.db,400,self.probe)
        replacement=self.media/'replacement'; replacement.write_bytes(b'newfile')
        os.utime(replacement,ns=(old,old)); replacement.replace(p)
        self.g.discover_manual(self.db,[str(self.media)])
        self.g.scan_pending(self.db,400,self.probe)
        self.assertEqual(len(self.db.pending()),2)
    def test_native_video_roots_include_live_recordings_not_collections(self):
        self.assertIn('/var/lib/jellyfin/data/livetv/recordings',self.g.ROOTS)
        self.assertNotIn('/var/lib/jellyfin/data/collections',self.g.ROOTS)
    def test_preserved_old_mtime_and_timezone_do_not_hide_manual_file(self):
        p=self.file('line\nbreak.mkv'); os.utime(p,(1,1))
        with patch.dict(os.environ,{'TZ':'America/Mexico_City'}):
            self.g.discover_manual(self.db,[str(self.media)])
        self.g.scan_pending(self.db,400,self.probe)
        self.assertEqual(len(self.db.pending()),1)
    def test_outbox_failure_rolls_back_scanned_mark(self):
        p=self.file(); self.db.queue(str(p),'manual')
        self.db.conn.execute("CREATE TRIGGER fail_outbox BEFORE INSERT ON outbox BEGIN SELECT RAISE(FAIL, 'disk write failed'); END")
        with self.assertRaises(sqlite3.DatabaseError): self.g.scan_pending(self.db,1,self.probe)
        self.db.conn.execute('DROP TRIGGER fail_outbox')
        self.g.scan_pending(self.db,1,self.probe)
        self.assertEqual(len(self.db.pending()),1)
    def test_probe_errors_retry_and_do_not_starve_other_work(self):
        a=self.file(); b=self.file('b.mkv')
        for p in (a,b): self.db.queue(str(p),'manual')
        self.assertNotEqual(self.g.scan_pending(self.db,1,lambda p:('ERROR','timeout')),0)
        seen=[]
        self.g.scan_pending(self.db,1,lambda p:(seen.append(p) or ('OK','tagged Spanish')))
        self.assertEqual(seen,[str(b)])
        self.g.scan_pending(self.db,1,self.probe)
        self.assertEqual(len(self.db.pending()),2)
    def assert_mutating_probe_is_not_committed(self, p, mutation):
        self.db.queue(str(p),'manual')
        before = p.stat()
        def mutate(path):
            mutation(Path(path))
            return self.probe(path)
        result = self.g.scan_pending(self.db,1,mutate)
        after = p.stat()
        self.assertNotEqual(result,0)
        self.assertEqual(self.db.pending(),[])
        self.assertIsNone(self.db.conn.execute('SELECT checked FROM jobs WHERE path=?',(str(p),)).fetchone()[0])
        # Both the absent assessment and retryable job must survive restart.
        self.db.close(); self.db = self.g.Store(self.root/'state.sqlite3')
        self.assertEqual(self.db.pending(),[])
        self.assertIsNone(self.db.conn.execute('SELECT checked FROM jobs WHERE path=?',(str(p),)).fetchone()[0])
        self.g.discover_manual(self.db,[str(self.media)])
        self.assertEqual(self.g.scan_pending(self.db,1,self.probe),0)
        self.assertEqual(len(self.db.pending()),1)
        self.assertEqual(self.db.conn.execute('SELECT checked FROM jobs WHERE path=?',(str(p),)).fetchone()[0],self.g.fingerprint(p))
        return before, after
    def test_mutating_file_during_probe_is_not_committed(self):
        # Metadata identity, not a content hash: equal-size writes can share
        # mtime AND ctime on ZFS even though Python exposes *_ns fields.
        p = self.file()
        before, after = self.assert_mutating_probe_is_not_committed(
            p, lambda path: path.write_bytes(b'changed-size'))
        self.assertEqual((before.st_dev,before.st_ino),(after.st_dev,after.st_ino))
        self.assertNotEqual(before.st_size,after.st_size)
    def test_same_size_replacement_during_probe_is_not_committed(self):
        p = self.file()
        replacement = self.media/'replacement'
        replacement.write_bytes(b'newfile')
        old = p.stat()
        os.utime(replacement,ns=(old.st_atime_ns,old.st_mtime_ns))
        before, after = self.assert_mutating_probe_is_not_committed(p,replacement.replace)
        self.assertEqual(before.st_size,after.st_size)
        self.assertEqual(before.st_mtime_ns,after.st_mtime_ns)
        self.assertNotEqual((before.st_dev,before.st_ino),(after.st_dev,after.st_ino))
    def test_same_size_timestamp_change_during_probe_is_not_committed(self):
        p = self.file()
        def mutate(path):
            old = path.stat()
            path.write_bytes(b'changed')
            # Explicitly advance metadata; never depend on elapsed wall time,
            # sleeps, or the filesystem clock ticking between rapid writes.
            os.utime(path,ns=(old.st_atime_ns,old.st_mtime_ns + 2_000_000_000))
        before, after = self.assert_mutating_probe_is_not_committed(p,mutate)
        self.assertEqual((before.st_dev,before.st_ino,before.st_size),
                         (after.st_dev,after.st_ino,after.st_size))
        self.assertEqual(after.st_mtime_ns,before.st_mtime_ns + 2_000_000_000)
    def test_legacy_spool_migration_is_exact_idempotent_non_destructive(self):
        spool=self.root/'spool.txt'; data=('GUARDIA LATINO\nñ\n'+'x'*543).encode()
        spool.write_bytes(data)
        self.db.migrate_spool(spool); first=self.db.pending()
        self.db.migrate_spool(spool)
        self.assertEqual(self.db.pending(),first)
        self.assertEqual(first[0]['body'].encode(),data)
        self.assertEqual(spool.read_bytes(),data)
        self.db.ack([first[0]['id']]); self.db.migrate_spool(spool)
        self.assertEqual(self.db.pending(),[])
    def test_legacy_spool_append_preserved_but_rewrite_refused(self):
        spool=self.root/'spool.txt'; spool.write_text('old\n')
        self.db.migrate_spool(spool); spool.write_text('old\nnew\n')
        self.db.migrate_spool(spool)
        self.assertEqual([x['body'] for x in self.db.pending()],['old\n','new\n'])
        spool.write_text('rewritten')
        with self.assertRaises(RuntimeError): self.db.migrate_spool(spool)
    def records(self,path,date='2026-09-05T00:00:00Z',total=2):
        return {'records':[{'date':date,'data':{'importedPath':str(path)}}],'totalRecords':total}
    def test_failed_app_cannot_be_advanced_by_successful_app(self):
        p=self.file()
        with patch.object(self.g,'http_json',return_value=self.records(p,total=1)):
            self.g.discover_history(self.db,'radarr','fake','v3','key',10)
        with patch.object(self.g,'http_json',side_effect=[self.records(p),RuntimeError('HTTP 500')]):
            with self.assertRaises(RuntimeError): self.g.discover_history(self.db,'sonarr','fake','v3','key',10,page_size=1)
        self.assertIsNone(self.db.get_meta('cursor:sonarr'))
        self.assertIsNotNone(self.db.get_meta('cursor:radarr'))
    def test_history_cap_is_visible_and_cursor_not_advanced(self):
        with patch.object(self.g,'http_json',return_value=self.records(self.file())):
            with self.assertRaises(RuntimeError): self.g.discover_history(self.db,'sonarr','fake','v3','key',1,page_size=1)
        self.assertIsNone(self.db.get_meta('cursor:sonarr'))
    def assert_truncated_final_page_retries(self, multipage):
        # The omitted import is older than every returned row and outside inventory.
        paths = [self.root/f'history-only-{n}.mkv' for n in range(4)]
        records = [self.records(path, date=f'2026-09-0{5-n}T00:00:00Z')['records'][0]
                   for n, path in enumerate(paths)]
        if not multipage:
            records = records[2:]
            paths = paths[2:]
        total = len(records)
        pages = [{'records':records[n:n+2], 'totalRecords':total}
                 for n in range(0, total, 2)]
        truncated = [*pages[:-1], {**pages[-1], 'records':pages[-1]['records'][:-1]}]
        cursor = '2026-09-01T00:00:00+00:00'
        self.db.set_meta('cursor:sonarr', cursor)
        with patch.object(self.g, 'http_json', side_effect=truncated):
            with self.assertRaisesRegex(RuntimeError, 'history'):
                self.g.discover_history(self.db, 'sonarr', 'fake', 'v3', 'key', 10, page_size=2)
        self.db.close(); self.db = self.g.Store(self.root/'state.sqlite3')
        self.assertEqual(self.db.get_meta('cursor:sonarr'), cursor)
        self.assertEqual(self.db.conn.execute('SELECT path FROM jobs').fetchall(), [])
        with patch.object(self.g, 'http_json', side_effect=pages):
            self.g.discover_history(self.db, 'sonarr', 'fake', 'v3', 'key', 10, page_size=2)
        queued = {row[0] for row in self.db.conn.execute('SELECT path FROM jobs')}
        self.assertEqual(queued, {str(path) for path in paths})
        self.assertIn(str(paths[-1]), queued)
        self.assertEqual(self.db.get_meta('cursor:sonarr'),
                         self.g.parse_dt(records[0]['date']).isoformat())
    def test_truncated_one_page_preserves_cursor_and_retry_recovers_older_import(self):
        self.assert_truncated_final_page_retries(multipage=False)
    def test_truncated_last_of_multiple_pages_preserves_cursor_and_retry_recovers_older_import(self):
        self.assert_truncated_final_page_retries(multipage=True)
    def test_inclusive_equal_timestamp_boundary(self):
        self.db.set_meta('cursor:sonarr','2026-09-05T00:00:00+00:00')
        with patch.object(self.g,'http_json',return_value=self.records(self.file(),total=1)):
            self.g.discover_history(self.db,'sonarr','fake','v3','key',10)
        self.g.scan_pending(self.db,1,self.probe)
        self.assertEqual(len(self.db.pending()),1)
    def test_corrupt_state_is_not_silently_reset(self):
        broken=self.root/'broken.sqlite3'; broken.write_bytes(b'broken')
        with self.assertRaises(sqlite3.DatabaseError): self.g.Store(broken)
    def test_classification_does_not_claim_dialect_verification(self):
        status,detail=self.g.classify_tracks([{'tags':{'language':'spa'}}])
        self.assertEqual(status,'OK'); self.assertIn('dialecto no verificado',detail)
        self.assertEqual(self.g.classify_tracks([{'tags':{'language':'lat'}}])[0],'SOSPECHOSO')
        self.assertEqual(self.g.classify_tracks([{'tags':{'language':'zxx'}}])[0],'NO_APLICA')
    def test_no_audio_and_contradictory_titles(self):
        self.assertEqual(self.g.classify_tracks([])[0],'SIN_ESPANOL')
        self.assertEqual(self.g.classify_tracks([{'tags':{'language':'spa','title':'Castellano'}}])[0],'REVISAR_TAG')
    def test_unchanged_inventory_does_not_rewrite_every_file(self):
        self.file(); self.g.discover_manual(self.db,[str(self.media)])
        before=self.db.conn.total_changes
        self.g.discover_manual(self.db,[str(self.media)])
        self.assertEqual(self.db.conn.total_changes,before)
    def test_sqlite_connections_closed_on_corrupt_constructor(self):
        import gc, warnings
        broken=self.root/'bad.sqlite3'; broken.write_bytes(b'broken')
        with warnings.catch_warnings(record=True) as caught:
            warnings.simplefilter('always',ResourceWarning)
            try: self.g.Store(broken)
            except sqlite3.DatabaseError: pass
            gc.collect()
        self.assertEqual([str(x.message) for x in caught if issubclass(x.category,ResourceWarning)],[])
    def test_ack_is_explicit_idempotent_and_preserves_other_records(self):
        for n in range(2): self.db.queue(str(self.file(f'{n}.mkv')),'manual')
        self.g.scan_pending(self.db,2,self.probe)
        one,two=self.db.pending()
        self.db.ack([one['id']]); self.db.ack([one['id']])
        self.assertEqual(self.db.pending(),[two])

class Delivery(unittest.TestCase):
    def setUp(self):
        self.t=tempfile.TemporaryDirectory(dir=ROOT); self.addCleanup(self.t.cleanup)
        self.root=Path(self.t.name); self.n=module('chill_latino_gate_notify')
        self.remote=self.root/'remote.py'; self.sender=self.root/'sender.py'
        self.state=self.root/'remote.json'; self.log=self.root/'calls.jsonl'
        self.state.write_text(json.dumps([{'id':'a'*64,'body':'private fixture'}]))
        self.remote.write_text('''import json,sys,os
from pathlib import Path
p=Path(os.environ['FAKE_STATE']); log=Path(os.environ['FAKE_LOG'])
with log.open('a') as f: f.write(json.dumps(sys.argv[1:])+'\\n')
if os.environ.get('SSH_FAIL'): sys.exit(255)
if 'peek' in sys.argv[-1]: print(p.read_text())
elif 'ack' in sys.argv[-1]:
 if os.environ.get('ACK_FAIL'): sys.exit(1)
 ids=json.load(sys.stdin); p.write_text(json.dumps([x for x in json.loads(p.read_text()) if x['id'] not in ids])); print(json.dumps({'acked':ids}))
else: sys.exit(9)
''')
        self.sender.write_text('''import os,sys,json
from pathlib import Path
body=sys.stdin.read()
with Path(os.environ['FAKE_LOG']).open('a') as f: f.write(json.dumps({'send':body})+'\\n')
if os.environ.get('SEND_FAIL'): sys.exit(1)
print('SENDER SUCCESS OUTPUT MUST NOT ESCAPE')
''')
        self.env={**os.environ,'FAKE_STATE':str(self.state),'FAKE_LOG':str(self.log),'CHILL_SSH_JSON':json.dumps([sys.executable,str(self.remote)]),'CHILL_SENDER_JSON':json.dumps([sys.executable,str(self.sender)]),'CHILL_NOTIFY_LOCK':str(self.root/'lock')}
    def run_notify(self,**extra):
        return subprocess.run([sys.executable,str(PAYLOAD/'chill_latino_gate_notify.py')],env={**self.env,**extra},capture_output=True,text=True)
    def test_send_failure_preserves_pending_without_ack(self):
        r=self.run_notify(SEND_FAIL='1'); self.assertNotEqual(r.returncode,0)
        self.assertEqual(len(json.loads(self.state.read_text())),1)
        self.assertNotIn(' ack',self.log.read_text())
        self.assertEqual(r.stdout,'')
    def test_ssh_failure_visible_and_sender_not_called(self):
        r=self.run_notify(SSH_FAIL='1'); self.assertNotEqual(r.returncode,0)
        self.assertNotIn('"send":',self.log.read_text()); self.assertEqual(r.stdout,'')
    def test_ack_only_after_success_and_no_double_stdout_delivery(self):
        r=self.run_notify(); self.assertEqual(r.returncode,0,r.stderr)
        self.assertEqual(json.loads(self.state.read_text()),[]); self.assertEqual(r.stdout,'')
        rows=[json.loads(x) for x in self.log.read_text().splitlines()]
        self.assertIn('peek',rows[0][-1]); self.assertIn('send',rows[1]); self.assertIn('ack',rows[2][-1])
        self.assertIn('[chill-latino:'+('a'*64)+']',rows[1]['send'])
        self.assertIn('huitecoya',rows[0]); self.assertIn('sudo -n',rows[0][-1])
    def test_ack_failure_keeps_same_id_for_at_least_once_retry(self):
        r=self.run_notify(ACK_FAIL='1'); self.assertNotEqual(r.returncode,0)
        self.assertEqual(len(json.loads(self.state.read_text())),1)
        r=self.run_notify(); self.assertEqual(r.returncode,0,r.stderr)
        sends=[json.loads(x)['send'] for x in self.log.read_text().splitlines() if '"send":' in x]
        self.assertEqual(sends[0],sends[1])
    def test_empty_queue_is_silent_no_sender(self):
        self.state.write_text('[]'); r=self.run_notify()
        self.assertEqual(r.returncode,0,r.stderr); self.assertEqual(r.stdout,'')
        self.assertNotIn('"send":',self.log.read_text())

if __name__=='__main__': unittest.main()
