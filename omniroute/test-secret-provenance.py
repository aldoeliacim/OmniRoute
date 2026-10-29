#!/usr/bin/env python3
import importlib.util
import io
import os
from pathlib import Path
import secrets
import tarfile
import tempfile
import unittest

spec = importlib.util.spec_from_file_location('provenance', os.environ['PROVENANCE_GUARD'])
assert spec is not None and spec.loader is not None
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)

class ProvenanceTests(unittest.TestCase):
    def test_public_and_unmatched(self):
        rows = [{'File':'fixture.py','Secret':'synthetic-public-value'}, {'File':'fixture.py','Secret':'synthetic-private-value'}]
        self.assertEqual(module.classify(rows,[('fixture.py',b'only synthetic-public-value appears here')]), (2,1,1))

    def test_redacted_values_rejected(self):
        for value in ('REDACTED','',None):
            with self.subTest(value=value), self.assertRaises(ValueError):
                module.classify([{'Secret':value}],[])

    def test_unrelated_public_path_does_not_approve_candidate(self):
        rows = [{'File':'candidate.js', 'Secret':'synthetic-shared-value'}]
        self.assertEqual(module.classify(rows,[('unrelated.js', b'synthetic-shared-value')]), (1,0,1))

    def test_native_scanner_public_and_unknown(self):
        scanner = os.environ['GITLEAKS']
        root = Path(tempfile.mkdtemp(prefix='provenance-test-'))
        release = root / 'release';release.mkdir()
        value = secrets.token_hex(32)
        (release/'fixture.py').write_text('api_key = "'+value+'"\n')
        archive = root/'public.tgz'
        with tarfile.open(archive,'w:gz') as tar:
            content=('public fixture '+value).encode()
            info=tarfile.TarInfo('package/fixture.py');info.size=len(content)
            tar.addfile(info,io.BytesIO(content))
        total, public = module.check(scanner,release,archive)
        self.assertGreater(total,0); self.assertEqual(total,public)
        other_archive=root/'other-public.tgz'
        with tarfile.open(other_archive,'w:gz') as tar:
            content=b'unrelated public text';info=tarfile.TarInfo('package/public.txt');info.size=len(content)
            tar.addfile(info,io.BytesIO(content))
        with self.assertRaises(ValueError): module.check(scanner,release,other_archive)
        unrelated=root/'unrelated-path.tgz'
        with tarfile.open(unrelated,'w:gz') as tar:
            content=('public fixture '+value).encode();info=tarfile.TarInfo('package/unrelated.py');info.size=len(content)
            tar.addfile(info,io.BytesIO(content))
        with self.assertRaises(ValueError): module.check(scanner,release,unrelated)

    def test_native_scanner_empty_release(self):
        root=Path(tempfile.mkdtemp(prefix='provenance-empty-'));release=root/'release';release.mkdir()
        archive=root/'empty.tgz'
        with tarfile.open(archive,'w:gz'): pass
        self.assertEqual(module.check(os.environ['GITLEAKS'],release,archive),(0,0))

if __name__ == '__main__': unittest.main()
