"""Opt-in target-kernel test; controls only a bounded synthetic FFmpeg unit.
Not a unittest discovery target; production qBt/Jellyfin are never contacted.
"""
import pathlib,signal,subprocess,tempfile,time,threading
import chill_io_gate as gate
from test_io import FakeQbt

def main():
    unit='chill-integration-canary.service'
    subprocess.run(['systemd-run','--unit='+unit,'--collect','--property=RuntimeMaxSec=90','ffmpeg','-nostdin','-loglevel','error','-re','-f','lavfi','-i','sine=frequency=440:sample_rate=8000','-t','75','-f','null','-'],check=True)
    proc=gate.Processes(['/system.slice/'+unit]);rows=[]
    try:
        for _ in range(50):
            rows=proc.scan()
            if rows:break
            time.sleep(.1)
        assert len(rows)==1,rows
        row=rows[0];pid=row['pid'];assert 'ffmpeg' in row['exe'];assert gate.is_batch(row,['/system.slice/'+unit])
        with tempfile.TemporaryDirectory(prefix='chill-kernel-test-') as tmp:
            state=pathlib.Path(tmp)/'state.json';q=FakeQbt();c=gate.Controller(state,proc,q)
            c.pause_all();time.sleep(.1);assert proc.inspect(pid)['state']=='T'
            assert gate.Controller(state,proc,q).cleanup();time.sleep(.1);assert proc.inspect(pid)['state']!='T'
            samples=[];stop=threading.Event()
            def sample():
                while not stop.wait(.05):samples.append(proc.inspect(pid)['state'])
            thread=threading.Thread(target=sample);thread.start();start=time.monotonic()
            try:c.frame(True,time.sleep)
            finally:stop.set();thread.join()
            elapsed=time.monotonic()-start;assert elapsed>=5
            assert 'T' in samples and any(x!='T' for x in samples)
            assert c.cleanup();time.sleep(.1)
            # A stop not acquired by the controller must remain stopped.
            assert proc.send(gate.identity(proc.inspect(pid)),signal.SIGSTOP);time.sleep(.1)
            manual=gate.Controller(state,proc,q);manual.pause_all();assert manual.cleanup();time.sleep(.1)
            assert proc.inspect(pid)['state']=='T'
            assert proc.send(gate.identity(proc.inspect(pid)),signal.SIGCONT)
            print({'real_pidfd_stop_resume':'PASS','restart_ownership':'PASS','manual_stop_preserved':'PASS','duty_seconds':round(elapsed,3),'running_samples':sum(x!='T' for x in samples),'stopped_samples':samples.count('T'),'binary':row['exe'],'cgroup':row['cgroup']})
    finally:
        for row in rows:
            now=proc.inspect(row['pid'])
            if now and now['state']=='T':proc.send(gate.identity(now),signal.SIGCONT)
        subprocess.run(['systemctl','stop',unit],check=True)

if __name__=='__main__':main()
