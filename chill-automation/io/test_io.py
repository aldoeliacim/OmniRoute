import importlib.util
import pathlib
import tempfile
import unittest
from unittest.mock import patch

HERE=pathlib.Path(__file__).parent
NEW=HERE/'chill_io_gate.py'
spec=importlib.util.spec_from_file_location('gate',NEW if NEW.exists() else HERE/'original.py')
gate=importlib.util.module_from_spec(spec); spec.loader.exec_module(gate)


class IdentificationTests(unittest.TestCase):
    def test_nix_ffmpeg_is_batch_but_jellyfin_cgroup_is_not(self):
        if not hasattr(gate,'is_batch'):
            # Exact deployed binary predicate, no /proc scan or signaling.
            self.assertEqual('/nix/store/hash-ffmpeg-full-9.0-bin/bin/ffmpeg',gate.BATCH_FFMPEG)
            return
        p=dict(exe='/nix/store/hash-ffmpeg-full-9.0-bin/bin/ffmpeg',
               cgroup='/system.slice/chill-batch.service',cmd=['ffmpeg','-i','/chill/movie.mkv'])
        self.assertTrue(gate.is_batch(p,['/system.slice/chill-batch.service']))
        p['cgroup']='/system.slice/jellyfin.service'
        self.assertFalse(gate.is_batch(p,['/system.slice']))
    def test_unknown_cgroup_never_assumed_batch(self):
        self.assertTrue(hasattr(gate,'is_batch'),'safe batch classification missing')
        p=dict(exe='/nix/store/x/bin/ffmpeg',cgroup='/user.slice/unknown',cmd=['ffmpeg'])
        self.assertFalse(gate.is_batch(p,[]))
    def test_paused_playback_is_not_watching(self):
        self.assertTrue(hasattr(gate,'active_sessions'),'active playback classifier missing')
        self.assertFalse(gate.active_sessions([dict(NowPlayingItem={'Id':'x'},PlayState={'IsPaused':True})]))
        self.assertTrue(gate.active_sessions([dict(NowPlayingItem={'Id':'x'},PlayState={'IsPaused':False})]))


class FakeProcesses:
    def __init__(self):
        self.rows={1:dict(pid=1,start=100,boot='boot',digest='a',state='S'),
                   2:dict(pid=2,start=101,boot='boot',digest='b',state='S')}
        self.calls=[]
    def inspect(self,pid): return self.rows.get(pid)
    def scan(self): return list(self.rows.values())
    def send(self,identity,sig):
        p=self.rows.get(identity['pid'])
        if not p or any(p[k]!=identity[k] for k in ('pid','start','boot','digest')): return False
        self.calls.append((p['pid'],sig))
        p['state']='T' if sig==gate.signal.SIGSTOP else 'S'
        return True


class FakeQbt:
    def __init__(self):
        self.limits={'download':9000000,'upload':2000000}
        self.torrents=[]; self.calls=[]; self.fail=0
    def get(self,endpoint,**query):
        if endpoint=='torrents/info': return [dict(t) for t in self.torrents]
        for direction in self.limits:
            if endpoint=='transfer/'+direction+'Limit': return self.limits[direction]
        raise AssertionError(endpoint)
    def post(self,endpoint,**fields):
        self.calls.append((endpoint,fields))
        if self.fail: self.fail-=1; raise OSError('simulated outage')
        for direction in self.limits:
            if endpoint=='transfer/set'+direction.title()+'Limit':
                self.limits[direction]=int(fields['limit']); return
        for t in self.torrents:
            if t['hash']!=fields['hashes']: continue
            if endpoint=='torrents/stop': t['state']='stoppedDL'
            elif endpoint=='torrents/start': t['state']='checkingDL'
            elif endpoint=='torrents/addTags': t['tags']=fields['tags']
            elif endpoint=='torrents/removeTags': t['tags']=''
            else: raise AssertionError(endpoint)


class OwnershipTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory(); self.addCleanup(self.tmp.cleanup)
        self.path=pathlib.Path(self.tmp.name)/'state.json'
        self.proc=FakeProcesses(); self.qbt=FakeQbt()
    def controller(self):
        self.assertTrue(hasattr(gate,'Controller'),'durable owner/controller missing')
        return gate.Controller(self.path,self.proc,self.qbt,pause_rechecks=True)
    def test_manual_process_stop_never_resumed(self):
        self.proc.rows[1]['state']='T'
        c=self.controller(); c.pause_all(); c.cleanup()
        self.assertNotIn((1,gate.signal.SIGCONT),self.proc.calls)
        self.assertEqual(self.proc.rows[1]['state'],'T')
    def test_restart_recovers_only_owned_identity(self):
        c=self.controller(); c.pause_all()
        self.assertTrue(self.path.exists())
        self.controller().cleanup()
        self.assertEqual([p['state'] for p in self.proc.rows.values()],['S','S'])
    def test_pid_reuse_never_signaled(self):
        c=self.controller(); c.pause_all(); self.proc.calls.clear()
        self.proc.rows[1].update(start=999,digest='different')
        self.controller().cleanup()
        self.assertFalse(any(pid==1 for pid,sig in self.proc.calls))
    def test_limit_failure_retried_during_unchanged_busy(self):
        c=self.controller(); self.qbt.fail=1
        c.qbt_tick(True); c.qbt_tick(True)
        self.assertEqual(self.qbt.limits,dict(download=gate.CAP,upload=2000000))
        self.assertGreaterEqual(sum(e=='transfer/setDownloadLimit' for e,f in self.qbt.calls),2)
    def test_restart_restores_previous_not_unlimited_limits(self):
        c=self.controller(); c.qbt_tick(True)
        self.controller().cleanup()
        self.assertEqual(self.qbt.limits,dict(download=9000000,upload=2000000))
    def test_external_limit_change_is_not_overwritten_on_cleanup(self):
        c=self.controller(); c.qbt_tick(True); self.qbt.limits['download']=1000000
        c.cleanup(); self.assertEqual(self.qbt.limits['download'],1000000)
    def test_new_recheck_is_handled_while_still_busy(self):
        c=self.controller(); c.qbt_tick(True)
        self.qbt.torrents=[dict(hash='a'*40,added_on=123,state='checkingDL',tags='')]
        c.qbt_tick(True)
        self.assertEqual(self.qbt.torrents[0]['state'],'stoppedDL')
        c.qbt_tick(True); self.controller().cleanup()
        self.assertEqual(self.qbt.torrents[0]['state'],'checkingDL')
    def test_manual_stopped_torrent_never_resumed(self):
        self.qbt.torrents=[dict(hash='a'*40,added_on=123,state='stoppedDL',tags='')]
        c=self.controller(); c.qbt_tick(True); c.cleanup()
        self.assertFalse(any(e=='torrents/start' for e,f in self.qbt.calls))
    def test_readded_hash_not_resumed(self):
        self.qbt.torrents=[dict(hash='a'*40,added_on=123,state='checkingDL',tags='')]
        c=self.controller(); c.qbt_tick(True); self.qbt.torrents[0]['added_on']=456
        self.controller().cleanup()
        self.assertEqual(self.qbt.torrents[0]['state'],'stoppedDL')
    def test_removed_ownership_tag_revokes_resume_permission(self):
        self.qbt.torrents=[dict(hash='a'*40,added_on=123,state='checkingDL',tags='')]
        c=self.controller(); c.qbt_tick(True); self.qbt.torrents[0]['tags']=''
        c.cleanup(); self.assertEqual(self.qbt.torrents[0]['state'],'stoppedDL')
    def test_failed_restore_keeps_durable_state_for_retry(self):
        c=self.controller(); c.qbt_tick(True); self.qbt.fail=1; c.cleanup()
        self.assertIn('download',c.state['limits'])
        self.controller().cleanup(); self.assertEqual(self.qbt.limits['download'],9000000)
    def test_timed_frames_rotate_fairly_and_wait_in_run_and_stop_states(self):
        c=self.controller(); observations=[]
        def wait(seconds):
            observations.append((seconds,[pid for pid,p in self.proc.rows.items() if p['state']!='T']))
            return False
        c.frame(True,wait); c.frame(True,wait)
        self.assertEqual(observations,[(1.25,[1]),(3.75,[]),(1.25,[2]),(3.75,[])])
    def test_frame_interruption_cleans_up_owned_processes(self):
        c=self.controller()
        c.frame(True,lambda seconds:True)
        self.assertEqual([p['state'] for p in self.proc.rows.values()],['S','S'])


if __name__=='__main__': unittest.main(verbosity=2)
