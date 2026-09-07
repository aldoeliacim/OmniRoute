import importlib.util
import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch
ROOT=Path(__file__).resolve().parents[1]
P=ROOT/'payloads'

class Health(unittest.TestCase):
    def setUp(self):
        path=P/'chill_health_probe.py'
        self.assertTrue(path.exists(),'missing native health probe')
        spec=importlib.util.spec_from_file_location('health',path)
        self.h=importlib.util.module_from_spec(spec); spec.loader.exec_module(self.h)
        self.calls=[]
        self.sessions=[]
        self.limit=5242880
        self.configured_limit=5242880
        self.controller='ActiveState=active\nSubState=running\nMainPID=42'
        self.files={
            '/etc/chill-secrets/jellyfin-key':'fixture-jellyfin-key',
            '/proc/42/cgroup':'0::/system.slice/chill-io-gate.service\n',
            '/proc/42/cmdline':'/nix/store/python/bin/python3\0/nix/store/io/chill_io_gate.py\0--apply\0',
            '/var/lib/chill-io-gate/state.json':json.dumps({'version':1,'processes':{},'limits':{},'torrents':{}}),
        }
        files=self.files
        def read_text(path,*args,**kwargs):
            value=files.get(str(path),FileNotFoundError())
            if isinstance(value,Exception): raise value
            return value
        self.addCleanup(patch.stopall)
        patch.object(self.h.Path,'read_text',read_text).start()
    def run_command(self,args):
        self.calls.append(args)
        if args[:2]==['systemctl','--failed']: return ''
        if args[:2]==['systemctl','is-active']: return 'active'
        if args[:2]==['systemctl','show']: return self.controller
        if args[:2]==['docker','ps']: return ''
        if args[0]=='findmnt': return '/downloads'
        if args[0]=='df': return 'Use%\n20%\n'
        if args[0]=='journalctl': return ''
        if args[0]=='zpool': return 'ONLINE' if 'health' in args else '20%'
        if args[0]=='zfs': return '0\n0\n'
        raise AssertionError(args)
    def get(self,url,headers=None):
        if url.endswith('/healthz'): return {'ok':True}
        if url.endswith('/transfer/info'): return {'up_rate_limit':self.limit}
        if url.endswith('/transfer/uploadLimit'): return self.configured_limit
        if url.endswith('/Sessions'):
            self.assertEqual(headers,{'X-Emby-Token':'fixture-jellyfin-key'})
            return self.sessions
        if url.endswith('/app/preferences'): return {'save_path':'/downloads/qbt','temp_path_enabled':True,'temp_path':'/downloads/incomplete'}
        if url.endswith('/health'): return []
        raise AssertionError(url)
    def checks(self,get=None,command=None):
        return self.h.check_health(run=command or self.run_command,get=get or self.get,key_reader=lambda path:'test-key')
    def test_healthy_native_stack_silent(self):
        self.assertEqual(self.checks(),[])
        services=[x[-1] for x in self.calls if x[:2]==['systemctl','is-active']]
        self.assertIn('qbittorrent',services); self.assertNotIn('qbittorrent-nox',services)
        self.assertNotIn('romm',' '.join(' '.join(x) for x in self.calls))
    def test_each_api_failure_is_a_problem_not_empty_health(self):
        for suffix in ('/healthz','/transfer/info','/app/preferences','/health'):
            def get(url,headers=None):
                if url.endswith(suffix): raise RuntimeError('HTTP 500')
                return self.get(url,headers)
            with self.subTest(suffix=suffix): self.assertTrue(self.checks(get=get))
    def test_malformed_api_payloads_are_visible(self):
        for value in (None,{},'not-json'):
            self.assertTrue(self.checks(get=lambda url,headers=None:value))
    def test_indexer_error_not_silenced_but_warning_is_deferred(self):
        def get(url,headers=None):
            if url.endswith('/health'): return [{'type':'error','message':'indexer authentication failed'}]
            return self.get(url,headers)
        self.assertTrue(any('indexer authentication failed' in x for x in self.checks(get=get)))
        def warn(url,headers=None):
            if url.endswith('/health'): return [{'type':'warning','message':'indexer unavailable'}]
            return self.get(url,headers)
        self.assertEqual(self.checks(get=warn),[])
    def test_path_boundary_and_hot_temp_path(self):
        def get(url,headers=None):
            if url.endswith('/app/preferences'): return {'save_path':'/downloads-evil/qbt','temp_path_enabled':True,'temp_path':'/chill/staging/incomplete'}
            return self.get(url,headers)
        issues=self.checks(get=get)
        self.assertTrue(any('save_path' in x for x in issues)); self.assertTrue(any('temp_path' in x for x in issues))
    def test_command_failure_does_not_hide_other_checks(self):
        def run(args):
            if args[0]=='zpool': raise RuntimeError('permission denied')
            return self.run_command(args)
        issues=self.checks(command=run)
        self.assertTrue(any('zpool' in x for x in issues)); self.assertTrue(any(x[0]=='df' for x in self.calls))
    def test_disk_pool_snapshot_journal_thresholds(self):
        def run(args):
            if args[0]=='df': return 'Use%\n99%'
            if args[0]=='zpool': return 'DEGRADED' if 'health' in args else '95%'
            if args[0]=='zfs': return '1099511627777\n'
            if args[0]=='journalctl': return '\n'.join('error' for _ in range(41))
            return self.run_command(args)
        issues=self.checks(command=run)
        for marker in ('/downloads','/chill','root','DEGRADED','CAP','snapshots','journal'):
            with self.subTest(marker=marker): self.assertTrue(any(marker in x for x in issues),issues)
    def test_cli_findings_return_nonzero_and_empty_success_zero(self):
        with patch.object(self.h,'check_health',return_value=['API failed']): self.assertEqual(self.h.main(),1)
        with patch.object(self.h,'check_health',return_value=[]): self.assertEqual(self.h.main(),0)
    def test_replay_idle_unlimited_is_not_drift_but_pool89_survives(self):
        self.limit=self.configured_limit=0
        self.assertEqual(self.checks(),[])
        def run(args):
            if args[0]=='zpool' and 'cap' in args and args[-1]=='chill': return '89%'
            return self.run_command(args)
        self.assertEqual(self.checks(command=run),['chill pool CAP 89%'])

    def test_paused_is_idle_and_restored_finite_baseline_is_not_busy_drift(self):
        self.sessions=[{'NowPlayingItem':{'Id':'fixture'},'PlayState':{'IsPaused':True}}]
        for value in (0,10485760):
            self.limit=self.configured_limit=value
            with self.subTest(value=value): self.assertEqual(self.checks(),[])

    def test_busy_requires_finite_cap_and_preserves_tighter_manual_limit(self):
        self.sessions=[{'NowPlayingItem':{'Id':'fixture'},'PlayState':{'IsPaused':False}}]
        for value in (0,5242881):
            self.limit=self.configured_limit=value
            with self.subTest(value=value):
                self.assertTrue(any('upload limit drifted' in x for x in self.checks()))
        for value in (1048576,5242880):
            self.limit=self.configured_limit=value
            with self.subTest(value=value): self.assertEqual(self.checks(),[])

    def test_tighter_owned_cap_drift_is_visible(self):
        self.sessions=[{'NowPlayingItem':{'Id':'fixture'}}]
        self.files['/var/lib/chill-io-gate/state.json']=json.dumps({'version':1,'processes':{},'limits':{'upload':{'prior':1048576,'applied':1048576,'confirmed':True}},'torrents':{}})
        self.assertTrue(any('upload limit drifted' in x for x in self.checks()))
        self.limit=self.configured_limit=1048576
        self.assertEqual(self.checks(),[])

    def test_playback_and_configured_limit_endpoint_failure_fail_closed(self):
        self.limit=self.configured_limit=0
        for suffix in ('/Sessions','/transfer/uploadLimit'):
            def get(url,headers=None):
                if url.endswith(suffix): raise TimeoutError('credential must not leak')
                return self.get(url,headers)
            with self.subTest(suffix=suffix):
                issues=self.checks(get=get)
                self.assertTrue(any('probe failed' in x for x in issues),issues)
                self.assertNotIn('credential must not leak',' '.join(issues))
                if suffix=='/Sessions':
                    self.assertTrue(any('upload limit drifted' in x for x in issues),issues)

    def test_malformed_playback_never_authorizes_unlimited(self):
        self.limit=self.configured_limit=0
        for value in (None,{},[None],[{}],[{'NowPlayingItem':{},'PlayState':None}],
                      [{'NowPlayingItem':{'Id':'fixture'},'PlayState':{'IsPaused':'true'}}]):
            self.sessions=value
            with self.subTest(value=value):
                issues=self.checks()
                self.assertTrue(any('probe failed' in x for x in issues),issues)
                self.assertTrue(any('upload limit drifted' in x for x in issues),issues)

    def test_controller_or_credential_unavailable_never_authorizes_unlimited(self):
        self.limit=self.configured_limit=0
        for path in ('/etc/chill-secrets/jellyfin-key','/proc/42/cgroup','/proc/42/cmdline','/var/lib/chill-io-gate/state.json'):
            old=self.files[path]; self.files[path]=PermissionError()
            try:
                issues=self.checks()
                self.assertTrue(any('probe failed' in x for x in issues),issues)
                self.assertTrue(any('upload limit drifted' in x for x in issues),issues)
            finally: self.files[path]=old
        for unit in ('ActiveState=inactive\nSubState=dead\nMainPID=0','ActiveState=active\nSubState=running\nMainPID=0'):
            self.controller=unit
            self.assertTrue(any('probe failed' in x for x in self.checks()))

    def test_corrupt_or_unclean_ledger_does_not_become_idle_green(self):
        self.limit=self.configured_limit=0
        for state in ('not-json',json.dumps({'version':2}),json.dumps({'version':1,'processes':{},'limits':{'upload':{'prior':0,'applied':5242880,'confirmed':True}},'torrents':{}})):
            self.files['/var/lib/chill-io-gate/state.json']=state
            with self.subTest(state=state): self.assertTrue(self.checks())

    def test_old_dynamic_controller_without_ledger_can_prove_idle(self):
        self.files['/proc/42/cmdline']='/nix/store/python/bin/python3\0/usr/local/bin/chill_io_gate.py\0'
        self.files['/var/lib/chill-io-gate/state.json']=FileNotFoundError()
        self.limit=self.configured_limit=0
        self.assertEqual(self.checks(),[])

    def test_effective_or_configured_busy_limit_drift_remains_visible(self):
        self.sessions=[{'NowPlayingItem':{'Id':'fixture'}}]
        self.configured_limit=0
        self.assertTrue(any('upload limit drifted' in x for x in self.checks()))
        self.configured_limit=5242880; self.limit=0
        self.assertTrue(any('upload limit drifted' in x for x in self.checks()))

    def test_new_idle_controller_before_first_mutation_has_no_ledger(self):
        # Controller.save is called only on ownership mutations. Its first
        # idle lifetime legitimately has a lock but no state.json yet.
        self.files['/var/lib/chill-io-gate/state.json']=FileNotFoundError()
        self.limit=self.configured_limit=0
        self.assertEqual(self.checks(),[])

    def test_null_ledger_is_not_an_absent_legacy_ledger(self):
        self.files['/var/lib/chill-io-gate/state.json']='null'
        self.assertTrue(any('probe failed' in x for x in self.checks()))

    def test_wrong_controller_identity_empty_key_and_restart_fail_closed(self):
        self.limit=self.configured_limit=0
        for path,value in (('/proc/42/cgroup','0::/system.slice/other.service'),
                           ('/proc/42/cmdline','/nix/store/python/bin/python3\0/not-the-gate.py\0'),
                           ('/etc/chill-secrets/jellyfin-key','')):
            old=self.files[path]; self.files[path]=value
            try: self.assertTrue(any('probe failed' in x for x in self.checks()))
            finally: self.files[path]=old
        reads=0
        def run(args):
            nonlocal reads
            if args[:2]==['systemctl','show']:
                reads+=1
                return self.controller if reads==1 else self.controller.replace('42','43')
            return self.run_command(args)
        self.assertTrue(any('probe failed' in x for x in self.checks(command=run)))

    def test_busy_override_cannot_weaken_cap_and_boolean_limits_are_invalid(self):
        self.sessions=[{'NowPlayingItem':{'Id':'fixture'}}]
        self.limit=self.configured_limit=5242881
        with patch.dict(os.environ,{'CHILL_QBT_MAX_UPLOAD':'10485760'}):
            self.assertTrue(any('upload limit drifted' in x for x in self.checks()))
        for value in (None,True,-1,'0'):
            self.limit=value
            with self.subTest(value=value): self.assertTrue(any('probe failed' in x for x in self.checks()))

    def test_native_wrapper_propagates_ssh_failure(self):
        with tempfile.TemporaryDirectory(dir=ROOT) as tmp:
            fake=Path(tmp)/'ssh'; fake.write_text('#!/bin/sh\nprintf "%s\\n" "$*" >&2\nexit 255\n'); fake.chmod(0o755)
            r=subprocess.run(['bash',str(P/'chill_health_check.sh')],env={**os.environ,'PATH':tmp+':'+os.environ['PATH']},capture_output=True,text=True)
        self.assertNotEqual(r.returncode,0); self.assertIn('huitecoya',r.stderr)
        self.assertNotIn('pve',r.stderr); self.assertNotIn('dionysus',r.stderr)

if __name__=='__main__': unittest.main()
