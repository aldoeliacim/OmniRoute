import pathlib
import tempfile
import unittest
from unittest.mock import patch
import test_gc as safety

gc=safety.gc


class RaceTests(unittest.TestCase):
    setUp=safety.SafetyTests.setUp
    safe=safety.SafetyTests.safe
    def pack(self):
        pack=self.downloads/'pack'; pack.mkdir()
        self.src.rename(pack/'episode.mkv'); self.src=pack/'episode.mkv'
        self.files[0]['name']='pack/episode.mkv'
        src2=pack/'episode2.mkv'; src2.write_bytes(b'episode2')
        dst2=self.library/'episode2.mkv'; dst2.write_bytes(b'episode2')
        self.files.append(dict(name='pack/episode2.mkv',size=8,progress=1,priority=1))
        self.t['content_path']=str(pack)
        self.proofs={str(self.src):dict(path=str(self.dst),size=8,file_id=15),
                     str(src2):dict(path=str(dst2),size=8,file_id=16)}
        return src2
    def test_complete_season_pack_can_pass_when_every_current_file_matches(self):
        self.pack(); self.assertTrue(self.safe())
    def test_earlier_library_file_changed_during_later_hash_rejects_whole_pack(self):
        second=self.pack(); original=gc.same_bytes
        def compare(source,dest,size):
            if source==second: self.dst.write_bytes(b'replaced')
            return original(source,dest,size)
        with patch.object(gc,'same_bytes',side_effect=compare):
            self.assertFalse(self.safe())
    def test_private_torrents_are_filtered_before_expensive_arr_reads(self):
        self.props['is_private']=True
        self.t['private']=True
        class Qbt:
            def get(inner,endpoint,**kwargs):
                return self.props if endpoint=='torrents/properties' else self.prefs
        class Arr:
            def proofs(inner,h): raise AssertionError('protected torrent reached arr')
        c=gc.Collector(Qbt(),[Arr()],self.guard,self.root/'manifest',self.policy)
        self.assertIsNone(c.assess(self.t))
    def test_current_arr_identity_changed_during_hash_does_not_pass_assessment(self):
        owner=self
        class Qbt:
            def get(self,endpoint,**kwargs):
                return {'torrents/files':owner.files,'torrents/properties':owner.props,
                        'app/preferences':owner.prefs,'torrents/info':[owner.t]}[endpoint]
        class Arr:
            calls=0
            def proofs(self,h):
                self.calls+=1
                proof={k:dict(v) for k,v in owner.proofs.items()}
                if self.calls>1: proof[str(owner.src)]['file_id']=99
                return proof
        c=gc.Collector(Qbt(),[Arr()],self.guard,self.root/'manifest',self.policy)
        self.assertIsNone(c.assess(self.t))


class MountIdentityTests(unittest.TestCase):
    def test_mount_replacement_detected_even_when_device_stays_same(self):
        with tempfile.TemporaryDirectory() as d:
            guard=gc.MountGuard(d,'scratch/downloads')
            row=f'175 66 0:57 / {d} rw - zfs scratch/downloads rw\n'
            with patch.object(pathlib.Path,'read_text',return_value=row): guard.check()
            with patch.object(pathlib.Path,'read_text',return_value=row.replace('175 ','176 ',1)):
                with self.assertRaises(RuntimeError): guard.check()


if __name__=='__main__': unittest.main(verbosity=2)
