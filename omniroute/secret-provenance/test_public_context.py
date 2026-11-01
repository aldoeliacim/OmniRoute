import importlib.util
from pathlib import Path
import unittest

p=Path(__file__).with_name('verify-secret-provenance.py')
spec=importlib.util.spec_from_file_location('gate',p)
assert spec is not None and spec.loader is not None
gate=importlib.util.module_from_spec(spec); spec.loader.exec_module(gate)

class PublicContextTest(unittest.TestCase):
    def test_unique_context_rejects_copied_public_values(self):
        value=b'SYNTHETIC_PUBLIC_VALUE'
        prefix=b'A'*70; suffix=b'B'*70
        original=prefix+b'api_key="'+value+b'"'+suffix+b' before'
        candidate=prefix+b'api_key="'+value+b'"'+suffix+b' after'
        row={'RuleID':'generic-api-key','Secret':value.decode(),'Match':('api_key="'+value.decode()+'"'),'StartLine':1}
        self.assertTrue(gate.public_context_exact(candidate,original,row))
        self.assertFalse(gate.public_context_exact(candidate+b' api_key="'+value+b'"',original,row))
        self.assertFalse(gate.public_context_exact(candidate.replace(b'A'*64,b'C'*64,1),original,row))
        self.assertFalse(gate.public_context_exact(candidate,original+b' api_key="'+value+b'"',row))
        self.assertFalse(gate.public_context_exact(candidate,original,{**row,'Match':'not-present'}))

if __name__=='__main__': unittest.main()
