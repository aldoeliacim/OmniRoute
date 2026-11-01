import importlib.util,json,os,secrets,subprocess,tempfile,unittest
from pathlib import Path
base=Path(__file__).parent
spec=importlib.util.spec_from_file_location('gate',base/'verify-secret-provenance.py')
assert spec is not None and spec.loader is not None
gate=importlib.util.module_from_spec(spec);spec.loader.exec_module(gate)
class RelocationAttackTest(unittest.TestCase):
    def test_actual_scanner_rejects_moved_unique_public_block(self):
        root=Path(tempfile.mkdtemp(prefix='relocation-negative-',dir=os.environ.get('TMPDIR',str(base))))
        secret=secrets.token_hex(32).encode()
        block=b'A'*96+b'\nconst api_key = "'+secret+b'";\n'+b'B'*96
        original=b'//source-start\n'+block+b'\n//source-end\n'
        candidate=b'//different-prefix\n'+b'Q'*300+b'\n'+block+b'\n//source-end\n'
        f=root/'candidate.js'; f.write_bytes(candidate)
        p=subprocess.run([os.environ.get('GITLEAKS','/home/hal/.local/bin/gitleaks'),'dir',str(f),'--config',str(base/'gitleaks-default.toml'),'--no-banner','--report-format=json','--report-path=-'],stdout=subprocess.PIPE,stderr=subprocess.PIPE,check=False)
        self.assertEqual(p.returncode,1)
        rows=json.loads(p.stdout); selected=[x for x in rows if x.get('Secret','').encode()==secret]
        self.assertEqual(len(selected),1)
        self.assertFalse(gate.public_context_exact(candidate,original,selected[0]))
if __name__=='__main__':unittest.main()
