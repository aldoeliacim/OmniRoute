import importlib.util
from pathlib import Path
import unittest

p=Path(__file__).with_name('verify-secret-provenance.py')
spec=importlib.util.spec_from_file_location('gate',p)
assert spec is not None and spec.loader is not None
gate=importlib.util.module_from_spec(spec)
spec.loader.exec_module(gate)

class ExactRelocationTest(unittest.TestCase):
    def test_single_known_reference_is_the_only_permitted_change(self):
        original=b'prefix chunk-OLDTOKEN.js; const api="synthetic-public"; suffix'
        candidate=original.replace(b'chunk-OLDTOKEN.js',b'chunk-NEWTOKEN.js')
        self.assertTrue(gate.relocated_exact(candidate,original,b'chunk-OLDTOKEN.js',b'chunk-NEWTOKEN.js',b'synthetic-public'))
        self.assertFalse(gate.relocated_exact(candidate+b' injected',original,b'chunk-OLDTOKEN.js',b'chunk-NEWTOKEN.js',b'synthetic-public'))
        self.assertFalse(gate.relocated_exact(candidate.replace(b'synthetic-public',b'synthetic-other!'),original,b'chunk-OLDTOKEN.js',b'chunk-NEWTOKEN.js',b'synthetic-public'))
        self.assertFalse(gate.relocated_exact(candidate+b'synthetic-public',original,b'chunk-OLDTOKEN.js',b'chunk-NEWTOKEN.js',b'synthetic-public'))
        self.assertFalse(gate.relocated_exact(candidate,original,b'chunk-UNKNOWN_.js',b'chunk-NEWTOKEN.js',b'synthetic-public'))
        dup=original+b'chunk-OLDTOKEN.js'
        self.assertFalse(gate.relocated_exact(dup.replace(b'chunk-OLDTOKEN.js',b'chunk-NEWTOKEN.js',1),dup,b'chunk-OLDTOKEN.js',b'chunk-NEWTOKEN.js',b'synthetic-public'))

if __name__=='__main__':unittest.main()
