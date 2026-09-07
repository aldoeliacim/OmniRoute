import contextlib
import io
import json
import pathlib
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from unittest.mock import patch
import test_io as core

gate=core.gate


class MoreOwnershipTests(unittest.TestCase):
    setUp=core.OwnershipTests.setUp
    controller=core.OwnershipTests.controller
    def test_pending_stop_on_uninterruptible_process_is_canceled_by_cleanup(self):
        c=self.controller(); c.pause_all()
        self.proc.rows[1]['state']='D'  # STOP queued but not yet delivered by kernel
        self.proc.calls.clear(); c.cleanup()
        self.assertIn((1,gate.signal.SIGCONT),self.proc.calls)
    def test_signal_failure_does_not_discard_owned_pid(self):
        c=self.controller(); c.pause_all()
        with patch.object(self.proc,'send',side_effect=PermissionError('denied')):
            with contextlib.redirect_stderr(io.StringIO()): c.cleanup()
        self.assertIn('1',c.state['processes'])
        self.controller().cleanup()
        self.assertEqual(self.proc.rows[1]['state'],'S')
    def test_corrupt_state_refuses_reset(self):
        self.path.write_text('{bad')
        with self.assertRaises(ValueError): self.controller()
        self.assertEqual(self.proc.calls,[])
    def test_stale_boot_identity_not_resumed(self):
        c=self.controller(); c.pause_all(); self.proc.calls.clear()
        self.proc.rows[1]['boot']='new-boot'; c.cleanup()
        self.assertFalse(any(pid==1 for pid,s in self.proc.calls))


class PIDFDTests(unittest.TestCase):
    def test_unreadable_process_is_not_reported_as_gone(self):
        proc=object.__new__(gate.Processes); proc.proc=pathlib.Path('/fake'); proc.boot='boot'
        with patch.object(pathlib.Path,'read_text',side_effect=PermissionError('denied')):
            with self.assertRaises(PermissionError): proc.inspect(123)
    def test_identity_rechecked_after_pidfd_open_without_real_signals(self):
        proc=object.__new__(gate.Processes)
        owned=dict(pid=77,start=100,boot='b',digest='a')
        reused=dict(owned,start=101,state='T')
        with patch.object(gate.os,'pidfd_open',return_value=999) as opened, \
             patch.object(gate.os,'close') as closed, \
             patch.object(gate.signal,'pidfd_send_signal') as send, \
             patch.object(proc,'inspect',return_value=reused):
            self.assertFalse(proc.send(owned,gate.signal.SIGCONT))
            opened.assert_called_once_with(77); closed.assert_called_once_with(999)
            send.assert_not_called()
    def test_proc_stat_handles_spaces_and_nix_wrapped_executable(self):
        with tempfile.TemporaryDirectory() as d:
            root=pathlib.Path(d); p=root/'123'; p.mkdir()
            (root/'sys/kernel/random').mkdir(parents=True)
            (root/'sys/kernel/random/boot_id').write_text('boot')
            exe=root/'.ffmpeg-wrapped'; exe.write_text('not executable')
            (p/'exe').symlink_to(exe)
            (p/'stat').write_text('123 (ffmpeg ) spaces) S '+' '.join(['0']*18+['987']+['0']*20))
            (p/'cmdline').write_bytes(b'ffmpeg\0-i\0input\0')
            (p/'cgroup').write_text('0::/system.slice/chill-batch.service\n')
            proc=gate.Processes(['/system.slice/chill-batch.service'],proc=root)
            result=proc.scan()
            self.assertEqual(len(result),1); self.assertEqual(result[0]['start'],987)


class HTTPIntegrationTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory(); self.addCleanup(self.tmp.cleanup)
        self.limits={'download':0,'upload':2100000}; self.calls=[]; self.fail=True
        owner=self
        class Handler(BaseHTTPRequestHandler):
            def log_message(self,*args): pass
            def do_GET(self):
                value=[] if self.path=='/torrents/info' else owner.limits[self.path.split('/')[-1].replace('Limit','')]
                self.send_response(200); self.end_headers(); self.wfile.write(json.dumps(value).encode())
            def do_POST(self):
                import urllib.parse
                body=urllib.parse.parse_qs(self.rfile.read(int(self.headers['Content-Length'])).decode())
                owner.calls.append((self.path,body))
                if owner.fail:
                    owner.fail=False; self.send_response(503); self.end_headers(); return
                direction=self.path.split('/')[-1].removeprefix('set').removesuffix('Limit').lower()
                owner.limits[direction]=int(body['limit'][0])
                self.send_response(200); self.end_headers()
        self.server=ThreadingHTTPServer(('127.0.0.1',0),Handler)
        threading.Thread(target=self.server.serve_forever,daemon=True).start()
        self.addCleanup(self.server.server_close); self.addCleanup(self.server.shutdown)
        self.http=gate.HTTP(f'http://127.0.0.1:{self.server.server_port}')
    def test_real_http_failed_cap_retries_and_restart_restores_limits(self):
        path=pathlib.Path(self.tmp.name)/'state.json'
        c=gate.Controller(path,core.FakeProcesses(),self.http)
        with contextlib.redirect_stderr(io.StringIO()) as errors:
            c.qbt_tick(True)
        self.assertIn('retry-pending',errors.getvalue())
        c.qbt_tick(True)
        self.assertEqual(self.limits,dict(download=gate.CAP,upload=2100000))
        self.assertEqual(self.calls[0],('/transfer/setDownloadLimit',{'limit':[str(gate.CAP)]}))
        self.assertTrue(gate.Controller(path,core.FakeProcesses(),self.http).cleanup())
        self.assertEqual(self.limits,dict(download=0,upload=2100000))


if __name__=='__main__': unittest.main(verbosity=2)
