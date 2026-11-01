import importlib.util, json, os, subprocess, unittest
from pathlib import Path
base=Path(__file__).parent
spec=importlib.util.spec_from_file_location('gate',base/'verify-secret-provenance.py')
assert spec is not None and spec.loader is not None
gate=importlib.util.module_from_spec(spec);spec.loader.exec_module(gate)

class ReviewedSpanTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.relative='src/app/(dashboard)/dashboard/KimiSponsorBanner.tsx'
        cls.reviewdir=base/'reviewed-source'
        cls.data=(cls.reviewdir/'banner-one.tsx').read_bytes()
        p=subprocess.run([os.environ.get('GITLEAKS','/home/hal/.local/bin/gitleaks'),'dir',str(cls.reviewdir/'banner-one.tsx'),'--config',str(base/'gitleaks-default.toml'),'--no-banner','--report-format=json','--report-path=-'],stdout=subprocess.PIPE,stderr=subprocess.PIPE,check=False)
        assert p.returncode==1
        rows=json.loads(p.stdout); assert len(rows)==1
        cls.row=rows[0]
    def check(self,row):
        return gate.source_exception(self.relative,row,self.data,self.reviewdir,Path(os.environ.get('GITLEAKS','/home/hal/.local/bin/gitleaks')),base/'gitleaks-default.toml')
    def test_actual_scanner_row_is_accepted(self):
        self.assertTrue(self.check(self.row))
    def test_fabricated_columns_are_rejected(self):
        for key in ('StartColumn','EndColumn','EndLine'):
            with self.subTest(key=key): self.assertFalse(self.check({**self.row,key:self.row[key]+1}))
    def test_fabricated_match_is_rejected(self):
        self.assertFalse(self.check({**self.row,'Match':self.row['Secret']}))
    def test_changed_file_is_rejected(self):
        self.assertFalse(gate.source_exception(self.relative,self.row,self.data+b'\n',self.reviewdir,Path(os.environ.get('GITLEAKS','/home/hal/.local/bin/gitleaks')),base/'gitleaks-default.toml'))

if __name__=='__main__':unittest.main()
