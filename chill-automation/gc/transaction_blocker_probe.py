"""Standalone RED safety-contract probe, NOT a collector or deployment test.

Run as root: sudo -n /usr/bin/python3 -B transaction_blocker_probe.py -v
Only creates/removes temporary fixtures under this script's directory. No APIs.
Two contract assertions deliberately fail on Linux: rename/0700 and hardlink
pins do not revoke already-open descriptors. Other assertions are controls.
"""
import os
from pathlib import Path
import tempfile
import unittest


class IsolationContract(unittest.TestCase):
    def setUp(self):
        self.assertEqual(os.geteuid(), 0, 'requires root for real privilege separation')
        self.tmp = tempfile.TemporaryDirectory(prefix='isolation-probe-', dir=Path(__file__).parent)
        self.addCleanup(self.tmp.cleanup)
        self.base = Path(self.tmp.name)
        self.base.chmod(0o755)
        self.tree = self.base / 'source'
        self.library = self.base / 'library'
        for directory in (self.tree, self.library):
            directory.mkdir(mode=0o755)
            os.chown(directory, 65534, 65534)
        self.source = self.tree / 'episode'
        self.survivor = self.library / 'episode'
        for path in (self.source, self.survivor):
            path.write_bytes(b'original')
            os.chown(path, 65534, 65534)
        self.quarantine = self.base / 'quarantine'
        self.keep = self.base / 'keep'
        for path in (self.quarantine, self.keep):
            path.mkdir(mode=0o700)
            self.assertEqual(path.stat().st_uid, 0)
            self.assertEqual(path.stat().st_mode & 0o777, 0o700)
        self.pin = self.keep / 'pin'

    def actor(self, path, flags, operation):
        """Unprivileged actor opens before parent action; mutates after proof."""
        ready_r, ready_w = os.pipe()
        go_r, go_w = os.pipe()
        pid = os.fork()
        if pid == 0:
            try:
                os.close(ready_r); os.close(go_w)
                os.setgroups([]); os.setgid(65534); os.setuid(65534)
                fd = os.open(path, flags)
                os.write(ready_w, b'R')
                if os.read(go_r, 1) != b'G':
                    os._exit(4)
                try:
                    operation(fd)
                    os._exit(0)
                except PermissionError:
                    os._exit(10)
            except BaseException:
                os._exit(3)
        os.close(ready_w); os.close(go_r)
        ready = os.read(ready_r, 1); os.close(ready_r)
        self.assertEqual(ready, b'R', 'actor must open the real descriptor first')
        def finish():
            os.write(go_w, b'G'); os.close(go_w)
            _, status = os.waitpid(pid, 0)
            return os.waitstatus_to_exitcode(status)
        return finish

    def pin_survivor(self):
        self.assertEqual(self.keep.stat().st_dev, self.survivor.stat().st_dev)
        os.link(self.survivor, self.pin)
        for path, flags in ((self.pin, os.O_RDONLY), (self.keep, os.O_RDONLY | os.O_DIRECTORY)):
            fd = os.open(path, flags)
            try:
                os.fsync(fd)
            finally:
                os.close(fd)
        self.assertEqual(self.pin.read_bytes(), self.source.read_bytes())

    @staticmethod
    def add_late(fd):
        new = os.open('late', os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600, dir_fd=fd)
        try:
            os.write(new, b'unexpected valuable bytes')
        finally:
            os.close(new)

    def test_contract_root0700_quarantine_prevents_late_addition(self):
        finish = self.actor(self.tree, os.O_RDONLY | os.O_DIRECTORY, self.add_late)
        destination = self.quarantine / 'tree'
        self.assertEqual(self.tree.stat().st_dev, self.quarantine.stat().st_dev)
        os.rename(self.tree, destination)
        # Complete post-rename inventory is correct before the held-fd actor runs.
        self.assertEqual(sorted(p.name for p in destination.iterdir()), ['episode'])
        result = finish()
        self.assertEqual(result, 10, 'root0700 outer directory did NOT revoke a pre-opened child dirfd')
        self.assertFalse((destination / 'late').exists())

    def test_control_hardening_inner_directory_blocks_held_dirfd_addition(self):
        finish = self.actor(self.tree, os.O_RDONLY | os.O_DIRECTORY, self.add_late)
        destination = self.quarantine / 'tree'
        os.rename(self.tree, destination)
        os.chown(destination, 0, 0); os.chmod(destination, 0o700)
        self.assertEqual(finish(), 10)
        self.assertFalse((destination / 'late').exists())

    def test_contract_durable_pin_survives_already_open_writer(self):
        finish = self.actor(self.survivor, os.O_WRONLY, lambda fd: os.pwrite(fd, b'changed!', 0))
        self.pin_survivor()
        # Even extra root ownership + read-only mode cannot revoke this writer.
        os.chown(self.pin, 0, 0); os.chmod(self.pin, 0o400)
        self.assertEqual(self.pin.read_bytes(), b'original')
        self.assertEqual(finish(), 0, 'probe must exercise a successful stale-fd write')
        self.assertEqual(self.pin.read_bytes(), b'original',
                         'fsynced root0700 hardlink pin shares the writable survivor inode')

    def test_control_pin_survives_atomic_library_path_replacement(self):
        self.pin_survivor()
        replacement = self.library / 'replacement'
        replacement.write_bytes(b'changed!')
        os.replace(replacement, self.survivor)
        self.assertEqual(self.pin.read_bytes(), b'original')
        self.assertEqual(self.survivor.read_bytes(), b'changed!')


if __name__ == '__main__':
    unittest.main()
