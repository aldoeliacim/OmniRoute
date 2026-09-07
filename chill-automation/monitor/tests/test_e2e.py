"""Real staged CLI/database integration, with fake SSH transport and fake sender only."""
import json
import os
from pathlib import Path
import shlex
import sqlite3
import subprocess
import sys
import tempfile
import unittest
ROOT=Path(__file__).resolve().parents[1]
P=ROOT/'payloads'

class EndToEnd(unittest.TestCase):
    def setUp(self):
        self.t=tempfile.TemporaryDirectory(dir=ROOT); self.addCleanup(self.t.cleanup)
        self.root=Path(self.t.name); self.state=self.root/'state'; self.state.mkdir()
        self.spool=self.state/'spool.txt'
        self.raw=('GUARDIA LATINO\nñ\n'.encode()+b'x'*544)
        self.spool.write_bytes(self.raw)
        self.ssh=self.root/'fake_ssh.py'
        self.ssh.write_text('''import subprocess,sys,shlex
from pathlib import Path
args=shlex.split(sys.argv[-1])
assert args[:3]==['sudo','-n','python3']
assert args[4] in ('peek','ack')
state=args[args.index('--state-dir')+1]
# The transport lives in this test's private fixture, wherever the suite was copied.
fixture=Path(__file__).resolve().parent
if not Path(state).resolve().is_relative_to(fixture):
    sys.exit('state directory escapes fixture')
p=subprocess.run([sys.executable,*args[3:]],input=sys.stdin.read(),text=True,capture_output=True)
sys.stdout.write(p.stdout); sys.stderr.write(p.stderr); sys.exit(p.returncode)
''')
        self.sender=self.root/'sender.py'
        self.sender.write_text('''import os,sys
from pathlib import Path
body=sys.stdin.read()
with Path(os.environ['TEST_SEND_LOG']).open('a') as f: f.write(body+'\\n')
if os.environ.get('TEST_SEND_FAIL'): sys.exit(1)
''')
        self.env={**os.environ,'CHILL_SSH_JSON':json.dumps([sys.executable,str(self.ssh)]),'CHILL_SENDER_JSON':json.dumps([sys.executable,str(self.sender)]),'CHILL_NOTIFY_LOCK':str(self.root/'lock'),'TEST_SEND_LOG':str(self.root/'sent.txt'),'PYTHONWARNINGS':'error'}
    def gate(self,action,stdin=None):
        return subprocess.run([sys.executable,str(P/'chill_latino_gate.py'),action,'--state-dir',str(self.state)],input=stdin,capture_output=True,text=True,env=self.env)
    def notify(self,fail=False):
        return subprocess.run([sys.executable,str(P/'chill_latino_gate_notify.py'),'--state-dir',str(self.state),'--remote-script',str(P/'chill_latino_gate.py')],capture_output=True,text=True,env={**self.env,**({'TEST_SEND_FAIL':'1'} if fail else {})})
    def test_real_sqlite_migrate_send_failure_retry_ack_readback(self):
        self.assertEqual(len(self.raw),562)
        result=self.gate('migrate'); self.assertEqual(result.returncode,0,result.stderr)
        first=json.loads(self.gate('peek').stdout)
        self.assertEqual(first[0]['body'].encode(),self.raw)
        failed=self.notify(fail=True); self.assertNotEqual(failed.returncode,0)
        self.assertEqual(json.loads(self.gate('peek').stdout),first)
        done=self.notify(); self.assertEqual(done.returncode,0,done.stderr); self.assertEqual(done.stdout,'')
        self.assertEqual(json.loads(self.gate('peek').stdout),[])
        self.assertEqual(self.spool.read_bytes(),self.raw)
        self.assertEqual(self.gate('migrate').returncode,0)
        self.assertEqual(json.loads(self.gate('peek').stdout),[])
        conn=sqlite3.connect(self.state/'state.sqlite3')
        try:
            self.assertEqual(conn.execute('SELECT delivered FROM outbox WHERE id=?',(first[0]['id'],)).fetchone(),(1,))
            self.assertEqual(conn.execute('PRAGMA integrity_check').fetchone(),('ok',))
        finally: conn.close()
    def test_fake_transport_rejects_sibling_fixture_state(self):
        with tempfile.TemporaryDirectory(dir=ROOT, prefix=self.root.name+'-') as sibling:
            spy=self.root/'spy.py'; spy.write_text('print("escaped fixture boundary")')
            link=self.root/'outside'; link.symlink_to(sibling, target_is_directory=True)
            outside_paths=[Path(sibling), self.root/'..'/Path(sibling).name, link/'state']
            for state in outside_paths:
                for optimized in (False, True):
                    with self.subTest(state=str(state), optimized=optimized):
                        command=shlex.join(['sudo','-n','python3',str(spy),'peek','--state-dir',str(state)])
                        result=subprocess.run([sys.executable,*(['-O'] if optimized else []),str(self.ssh),command],input='',text=True,capture_output=True)
                        self.assertNotEqual(result.returncode,0,result.stdout)
                        self.assertNotIn('escaped fixture boundary',result.stdout)
                        self.assertIn('state directory escapes fixture',result.stderr)
    def test_peek_missing_db_fails_without_creating_state(self):
        r=self.gate('peek'); self.assertNotEqual(r.returncode,0)
        self.assertFalse((self.state/'state.sqlite3').exists())
    def test_unknown_ack_rolls_back_known_ack(self):
        self.assertEqual(self.gate('migrate').returncode,0)
        first=json.loads(self.gate('peek').stdout)
        r=self.gate('ack',json.dumps([first[0]['id'],'b'*64])); self.assertNotEqual(r.returncode,0)
        self.assertEqual(json.loads(self.gate('peek').stdout),first)

if __name__=='__main__': unittest.main()
