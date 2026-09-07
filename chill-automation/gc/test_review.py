import pathlib
import tempfile
import unittest
from unittest.mock import patch
import test_gc as safety

gc = safety.gc


class MountBoundaryReview(unittest.TestCase):
    def test_late_nested_mount_change_aborts_guard(self):
        with tempfile.TemporaryDirectory() as d:
            root = pathlib.Path(d)
            (root/'nested').mkdir()
            row = f'175 66 0:57 / {root} rw - zfs scratch/downloads rw\n'
            guard = gc.MountGuard(root, 'scratch/downloads')
            with patch.object(pathlib.Path, 'read_text', return_value=row):
                guard.check()
            row += f'176 175 0:57 / {root}/nested rw - zfs scratch/downloads rw\n'
            with patch.object(pathlib.Path, 'read_text', return_value=row):
                with self.assertRaises(RuntimeError):
                    guard.check()

    def test_same_device_nested_bind_mount_is_not_contained(self):
        with tempfile.TemporaryDirectory() as d:
            root = pathlib.Path(d)
            nested = root / 'bound'; nested.mkdir()
            source = nested / 'movie.mkv'; source.write_bytes(b'media')
            rows = (f'175 66 0:57 / {root} rw - zfs scratch/downloads rw\n'
                    f'176 175 0:57 /elsewhere {nested} rw - zfs scratch/downloads rw\n')
            with patch.object(pathlib.Path, 'read_text', return_value=rows):
                self.assertFalse(gc.MountGuard(root, 'scratch/downloads').contains(source))

    def test_bind_subdirectory_cannot_impersonate_expected_mount(self):
        with tempfile.TemporaryDirectory() as d:
            row = f'175 66 0:57 /different-subtree {d} rw - zfs scratch/downloads rw\n'
            with patch.object(pathlib.Path, 'read_text', return_value=row):
                with self.assertRaises(RuntimeError):
                    gc.MountGuard(d, 'scratch/downloads').check()


class SharedTreeReview(unittest.TestCase):
    setUp = safety.SafetyTests.setUp

    def test_new_unaccounted_pack_file_after_hashing_revokes_permission(self):
        from test_races import RaceTests
        RaceTests.pack(self)
        owner = self
        class Qbt:
            def get(self, endpoint, **kwargs):
                if endpoint == 'torrents/info':
                    (owner.src.parent/'new-important.mkv').write_bytes(b'keep')
                    return [owner.t]
                return {'torrents/files': owner.files, 'torrents/properties': owner.props,
                        'app/preferences': owner.prefs}[endpoint]
        class Arr:
            def proofs(self, h): return owner.proofs
        collector = gc.Collector(Qbt(), [Arr()], self.guard, self.root/'manifest', self.policy)
        self.assertIsNone(collector.assess(self.t))

    def test_torrent_added_during_hashing_revokes_deletion_permission(self):
        owner = self
        class Qbt:
            reads = 0
            def get(self, endpoint, **kwargs):
                if endpoint == 'torrents/info':
                    self.reads += 1
                    return [owner.t, dict(owner.t, hash='b'*40)]
                return {'torrents/files': owner.files, 'torrents/properties': owner.props,
                        'app/preferences': owner.prefs}[endpoint]
        class Arr:
            def proofs(self, h): return owner.proofs
        collector = gc.Collector(Qbt(), [Arr()], self.guard, self.root/'manifest', self.policy)
        self.assertIsNone(collector.assess(self.t))
