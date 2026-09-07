import ast
import importlib.util
import pathlib
import tempfile
import unittest

HERE = pathlib.Path(__file__).parent
NEW = HERE / 'chill_downloads_gc.py'
if NEW.exists():
    spec = importlib.util.spec_from_file_location('gc_repair', NEW)
    gc = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(gc)
else:
    # Replay the deployed eligibility expression without importing its destructive main.
    tree = ast.parse((HERE / 'original.py').read_text())
    expr = next(n.value for n in tree.body if isinstance(n, ast.Assign)
                and any(isinstance(t, ast.Name) and t.id == 'eligible' for t in n.targets))
    class Legacy:
        @staticmethod
        def eligible(t, files, props, prefs, proofs, guard, policy):
            return bool(eval(compile(ast.Expression(expr), '<deployed eligibility>', 'eval'),
                             {'ts': [t], 'done': {t['hash']}, 'MOUNT': str(guard.root)}))
    gc = Legacy()


class FakeGuard:
    def __init__(self, root):
        self.root = root
        self.online = True
    def check(self):
        if not self.online:
            raise RuntimeError('mount lost')
        return 17
    def contains(self, path):
        self.check()
        p = pathlib.Path(path).resolve(strict=True)
        return p != self.root and self.root in p.parents


class SafetyTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = pathlib.Path(self.tmp.name)
        self.downloads = self.root / 'downloads'
        self.library = self.root / 'library'
        self.downloads.mkdir(); self.library.mkdir()
        self.src = self.downloads / 'episode.mkv'; self.src.write_bytes(b'episode1')
        self.dst = self.library / 'episode.mkv'; self.dst.write_bytes(b'episode1')
        self.guard = FakeGuard(self.downloads)
        self.t = dict(hash='a'*40, progress=1, save_path=str(self.downloads),
                      content_path=str(self.src), state='stoppedUP', ratio=4,
                      seeding_time=1500000, ratio_limit=-2, seeding_time_limit=-2,
                      inactive_seeding_time_limit=-2, private=False)
        self.files = [dict(name='episode.mkv', size=8, progress=1, priority=1)]
        self.props = dict(is_private=False)
        self.prefs = dict(max_ratio_enabled=True, max_ratio=3,
                          max_seeding_time_enabled=True, max_seeding_time=20160,
                          max_inactive_seeding_time_enabled=False, max_inactive_seeding_time=-1)
        self.proofs = {str(self.src): dict(path=str(self.dst), size=8, file_id=15)}
        self.policy = dict(min_seed_seconds=86400, min_ratio=1)
    def safe(self):
        return gc.eligible(self.t, self.files, self.props, self.prefs,
                           self.proofs, self.guard, self.policy)
    def test_complete_current_copy_public_and_retention_is_eligible(self):
        self.assertTrue(self.safe())
    def test_season_pack_one_import_is_not_enough(self):
        (self.downloads / 'episode2.mkv').write_bytes(b'episode2')
        self.files.append(dict(name='episode2.mkv',size=8,progress=1,priority=1))
        self.assertFalse(self.safe())
    def test_unavailable_arr_is_not_import_proof(self):
        self.proofs = None
        self.assertFalse(self.safe())
    def test_history_without_current_file_identity_is_not_proof(self):
        self.proofs[str(self.src)].pop('file_id')
        self.assertFalse(self.safe())
    def test_deleted_destination_rejected(self):
        self.dst.unlink()
        self.assertFalse(self.safe())
    def test_same_size_replacement_rejected(self):
        self.dst.write_bytes(b'replaced')
        self.assertFalse(self.safe())
    def test_mount_loss_rejected(self):
        self.guard.online = False
        self.assertFalse(self.safe())
    def test_private_torrent_rejected(self):
        self.props['is_private'] = True
        self.assertFalse(self.safe())
    def test_unknown_private_flag_rejected(self):
        self.props = {}
        self.assertFalse(self.safe())
    def test_retention_is_eligibility_not_priority(self):
        self.t['seeding_time'] = 100
        self.assertFalse(self.safe())
    def test_ratio_obligation_is_not_bypassed_by_seeding_age(self):
        self.t['ratio'] = 0.1
        self.assertFalse(self.safe())
    def test_private_flag_conflict_rejected(self):
        self.t['private'] = True
        self.assertFalse(self.safe())
    def test_sibling_prefix_path_rejected(self):
        other = self.root / 'downloads-evil'; other.mkdir()
        f = other / 'episode.mkv'; f.write_bytes(b'episode1')
        self.t.update(save_path=str(other), content_path=str(f))
        self.proofs = {str(f): dict(path=str(self.dst), size=8, file_id=15)}
        self.assertFalse(self.safe())
    def test_symlink_escape_rejected(self):
        self.src.unlink(); self.src.symlink_to(self.dst)
        self.assertFalse(self.safe())
    def test_unwanted_file_cannot_be_silently_deleted(self):
        self.files[0]['priority'] = 0
        self.assertFalse(self.safe())
    def test_destination_on_download_mount_is_not_a_library_copy(self):
        other = self.downloads / 'other.mkv'; other.write_bytes(b'episode1')
        self.proofs[str(self.src)]['path'] = str(other)
        self.assertFalse(self.safe())
    def test_content_path_must_cover_all_torrent_files(self):
        other = self.downloads / 'unrelated'; other.mkdir()
        self.t['content_path'] = str(other)
        self.assertFalse(self.safe())
    def test_directory_deletion_footprint_requires_every_file_accounted(self):
        pack = self.downloads / 'pack'; pack.mkdir()
        source = pack / 'episode.mkv'; source.write_bytes(b'episode1')
        (pack / 'unaccounted.mkv').write_bytes(b'valuable')
        self.t['content_path'] = str(pack)
        self.files[0]['name'] = 'pack/episode.mkv'
        self.proofs = {str(source):dict(path=str(self.dst),size=8,file_id=15)}
        self.assertFalse(self.safe())
    def test_current_arr_size_mismatch_rejected(self):
        self.proofs[str(self.src)]['size'] = 100
        self.assertFalse(self.safe())


if __name__ == '__main__':
    unittest.main(verbosity=2)
