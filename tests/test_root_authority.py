import os
from pathlib import Path
import subprocess
import unittest

ROOT = Path(__file__).resolve().parents[1]
PYTHON = '/nix/store/1wbgna3xlprfllr1ysgpy9xiz0rxzglz-python3-3.12.15/bin/python3.12'
GATE = ROOT / 'root-promotion-gate.py'

# This worker runs as real host root, inside a private mount, PID and network
# namespace with only the read-only store and disposable tmpfs visible.
WORKER = r'''
import os, shutil, subprocess, sys
from pathlib import Path
base = Path('/var/lib/omniroute-promotion')
base.mkdir(parents=True, mode=0o755)
gate = base / 'root-promotion-gate.py'
gate.write_bytes(sys.stdin.buffer.read())
gate.chmod(0o755)
python = sys.executable
cmd = [python, '-I', str(gate)]
def run(*args, **kw):
    return subprocess.run(cmd + list(args), capture_output=True, text=True, timeout=5, **kw)
assert os.getuid() == 0 and os.geteuid() == 0
control = run('status')
assert control.returncode == 0, (control.returncode, control.stderr)
assert 'PROMOTION_DISABLED' in control.stdout
control = subprocess.run([str(gate), 'status'], capture_output=True, text=True, timeout=5)
assert control.returncode == 0 and 'PROMOTION_DISABLED' in control.stdout, (control.returncode, control.stderr)
for action in ('preswitch', 'switch'):
    r = run(action, 'fixture')
    assert r.returncode != 0 and 'UNQUALIFIED_PROMOTION_DRIVER' in r.stderr
for args in ((), ('status', 'extra'), ('unknown',)):
    assert run(*args).returncode != 0
# Writable file, writable parent, non-root ownership, symlink and executable
# identity/path substitutions must not be admitted even for status.
gate.chmod(0o775)
assert run('status').returncode != 0
gate.chmod(0o755)
base.chmod(0o777)
assert run('status').returncode != 0
base.chmod(0o755)
os.chown(gate, 65534, 65534)
assert run('status').returncode != 0
os.chown(gate, 0, 0)
gate.rename(base / 'other.py')
gate.symlink_to('other.py')
assert run('status').returncode != 0
gate.unlink(); (base / 'other.py').rename(gate)
# A non-root attacker cannot alter or substitute the installed gate.
pid = os.fork()
if pid == 0:
    os.setgroups([]); os.setgid(65534); os.setuid(65534)
    failures = 0
    for f in (lambda: gate.write_text('attacker'), lambda: gate.unlink(),
              lambda: (base / 'other').write_text('attacker')):
        try: f()
        except PermissionError: failures += 1
    os._exit(0 if failures == 3 else 1)
_, status = os.waitpid(pid, 0)
assert os.waitstatus_to_exitcode(status) == 0
assert run('status').returncode == 0
# The same bytes at another path do not confer authority.
shutil.copyfile(gate, '/tmp/alias.py'); os.chmod('/tmp/alias.py', 0o755)
r = subprocess.run([python, '-I', '/tmp/alias.py', 'status'], capture_output=True, timeout=5)
assert r.returncode != 0
# Supplying the source to a different executable/invocation cannot authorize it.
r = subprocess.run([python, '-I', '-c', "exec(compile(open('/var/lib/omniroute-promotion/root-promotion-gate.py').read(), '/var/lib/omniroute-promotion/root-promotion-gate.py', 'exec'))", 'status'], capture_output=True, timeout=5)
assert r.returncode != 0
print('root authority synthetic controls passed')
'''


class RootAuthority(unittest.TestCase):
    def test_root_owned_gate_and_attacker_controls(self):
        self.assertTrue(GATE.is_file(), 'root promotion gate is not implemented')
        cmd = ['sudo', '-n', 'bwrap', '--unshare-pid', '--unshare-net',
               '--unshare-ipc', '--unshare-uts', '--die-with-parent',
               '--ro-bind', '/nix/store', '/nix/store', '--proc', '/proc',
               '--dev', '/dev', '--tmpfs', '/tmp', '--tmpfs', '/var',
               '--chdir', '/', PYTHON, '-I', '-c', WORKER]
        result = subprocess.run(cmd, input=GATE.read_text(), capture_output=True, text=True, timeout=30)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn('root authority synthetic controls passed', result.stdout)

if __name__ == '__main__':
    unittest.main()
