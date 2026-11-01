import importlib.util,os,tempfile,unittest
from pathlib import Path
base=Path(__file__).parent
spec=importlib.util.spec_from_file_location('gate',base/'verify-secret-provenance.py')
assert spec is not None and spec.loader is not None
gate=importlib.util.module_from_spec(spec);spec.loader.exec_module(gate)
class TrustedInputTests(unittest.TestCase):
    def test_config_must_be_exact_default_policy(self):
        self.assertTrue(gate.approved_config(base/'gitleaks-default.toml'))
        root=Path(tempfile.mkdtemp(prefix='policy-negative-',dir=os.environ.get('TMPDIR',str(base)))); altered=root/'policy.toml'
        altered.write_text('[extend]\nuseDefault = true\n[allowlist]\npaths=["dist"]\n')
        self.assertFalse(gate.approved_config(altered))
    def test_classifier_tamper_fails(self):
        self.assertTrue(gate.approved_classifier(base/'classify-ast.cjs'))
        root=Path(tempfile.mkdtemp(prefix='classifier-negative-',dir=os.environ.get('TMPDIR',str(base)))); altered=root/'classifier.cjs'
        altered.write_bytes((base/'classify-ast.cjs').read_bytes()+b'\n')
        self.assertFalse(gate.approved_classifier(altered))
if __name__=='__main__':unittest.main()
