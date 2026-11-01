import importlib.util
from pathlib import Path
import unittest
p=Path(__file__).with_name('verify-secret-provenance.py')
spec=importlib.util.spec_from_file_location('gate',p)
assert spec is not None and spec.loader is not None
gate=importlib.util.module_from_spec(spec); spec.loader.exec_module(gate)
class PrefilterTest(unittest.TestCase):
    def test_structural_prefilter_never_accepts_string_literals(self):
        self.assertTrue(gate.looks_like_code('a=b.exampleProperty'))
        self.assertTrue(gate.looks_like_code('x.exampleProperty'))
        for text in ['syntheticPRIVATEkey1234567890','a["exampleProperty"]','x.exampleProperty()','a=b.exampleProperty;evil()', 'a.b\nother']:
            self.assertFalse(gate.looks_like_code(text))
if __name__=='__main__': unittest.main()
