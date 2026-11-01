import importlib.util
import os
import tempfile
import unittest
from pathlib import Path

BASE = Path(__file__).parent
spec = importlib.util.spec_from_file_location('gate', BASE / 'verify-secret-provenance.py')
assert spec is not None and spec.loader is not None
gate = importlib.util.module_from_spec(spec)
spec.loader.exec_module(gate)


class CandidateCoverageTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix='coverage-', dir=os.environ.get('TMPDIR', str(BASE)))
        self.root = Path(self.tmp.name) / 'release'
        self.root.mkdir()

    def tearDown(self):
        self.tmp.cleanup()

    def inventory(self):
        return gate.inventory_candidate(self.root)

    def test_internal_file_and_directory_links_are_covered(self):
        target = self.root / 'targets' / 'secret.js'
        target.parent.mkdir()
        target.write_text('const api_key = "synthetic";\n')
        (self.root / 'file-link.js').symlink_to('targets/secret.js')
        (self.root / 'dir-link').symlink_to('targets', target_is_directory=True)
        inventory = self.inventory()
        self.assertIn('targets/secret.js', inventory.files)
        self.assertEqual(inventory.links['file-link.js'], 'targets/secret.js')
        self.assertEqual(inventory.links['dir-link'], 'targets')

    def test_external_absolute_broken_and_cyclic_links_are_rejected(self):
        outside = Path(self.tmp.name) / 'outside.js'
        outside.write_text('secret')
        cases = {
            'external': lambda: (self.root / 'link').symlink_to('../outside.js'),
            'absolute': lambda: (self.root / 'link').symlink_to(outside),
            'broken': lambda: (self.root / 'link').symlink_to('missing'),
            'cycle': lambda: ((self.root / 'link').symlink_to('other'), (self.root / 'other').symlink_to('link')),
        }
        for name, create in cases.items():
            with self.subTest(name=name):
                for child in self.root.iterdir():
                    child.unlink()
                create()
                with self.assertRaises(ValueError):
                    self.inventory()

    def test_directory_link_cycles_are_rejected(self):
        (self.root/'a').mkdir();(self.root/'b').mkdir()
        (self.root/'a'/'to-b').symlink_to('../b',target_is_directory=True)
        (self.root/'b'/'to-a').symlink_to('../a',target_is_directory=True)
        with self.assertRaisesRegex(ValueError,'cyclic candidate directories'):
            self.inventory()

    def test_special_file_is_rejected(self):
        fifo = self.root / 'fifo'
        os.mkfifo(fifo)
        with self.assertRaises(ValueError):
            self.inventory()

    def test_empty_and_regular_candidate_are_allowed(self):
        self.assertEqual(self.inventory().files, {})
        path = self.root / 'ordinary.txt'
        path.write_text('ordinary')
        inventory = self.inventory()
        self.assertEqual(set(inventory.files), {'ordinary.txt'})
        self.assertEqual(inventory.links, {})


if __name__ == '__main__':
    unittest.main()
