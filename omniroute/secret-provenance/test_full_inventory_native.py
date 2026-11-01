"""Real native coverage regressions: bytes may not disappear behind names/types."""
import hashlib
import importlib.util
import io
import os
from pathlib import Path
import secrets
import subprocess
import tarfile
import tempfile
import unittest

BASE = Path(__file__).parent
spec = importlib.util.spec_from_file_location('coverage_gate', BASE / 'verify-secret-provenance.py')
assert spec is not None and spec.loader is not None
gate = importlib.util.module_from_spec(spec)
spec.loader.exec_module(gate)
SCANNER = Path(os.environ.get('GITLEAKS', '/home/hal/.local/bin/gitleaks'))
NODE = Path(os.environ.get('PROVENANCE_NODE', '/run/current-system/sw/bin/node'))
PARSER = Path(os.environ.get('PROVENANCE_PARSER', '/nix/store/90jcg19xa9lg2r0s6cr9098dxgp6hh5q-omniroute-runtime-cf690178-public-manifests/node_modules/@babel/parser/lib/index.js'))
PATHS = ('ordinary.js', 'node_modules/synthetic/index.js', '.git/fixture.js',
         'package-lock.json', 'fixture.png', 'fixture.bin', 'fixture.exe',
         'vendor/github.com/synthetic/file.js', 'gitleaks.toml')


class FullInventoryNativeTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp(prefix='full-inventory-', dir=os.environ.get('TMPDIR', str(BASE))))
        self.previous_hash = gate.ARCHIVE_SHA256
        self.archive = self.root / 'public.tgz'
        with tarfile.open(self.archive, 'w:gz'):
            pass
        gate.ARCHIVE_SHA256 = gate.sha256(self.archive)

    def tearDown(self):
        gate.ARCHIVE_SHA256 = self.previous_hash

    def check(self, release):
        return gate.check(SCANNER, release, self.archive, BASE / 'gitleaks-default.toml',
                          BASE / 'reviewed-source', NODE, PARSER, BASE / 'classify-ast.cjs')

    def test_path_and_magic_cannot_hide_identical_detector_bytes(self):
        content = ('exports.api_key = "' + secrets.token_hex(32) + '";\n').encode()
        for index, (relative, prefix) in enumerate((p, magic) for p in PATHS for magic in (b'', b'\x7fELF\x00\x00\n')):
            with self.subTest(path=relative, binary_prefix=bool(prefix)):
                release = self.root / str(index)
                target = release / relative
                target.parent.mkdir(parents=True)
                target.write_bytes(prefix + content)
                with self.assertRaisesRegex(ValueError, 'unmatched findings'):
                    self.check(release)

    def test_preserved_reviewer_dependency_alias_is_rejected(self):
        preserved = Path('/home/hal/omniroute-gate-final-review-20261101/fixtures/dependency-link/node_modules/synthetic/index.js')
        # The immutable Nix suite cannot depend on a host evidence directory.
        # In that boundary use the same producer shape, with a fresh synthetic key.
        content = preserved.read_bytes() if preserved.exists() else ('exports.api_key = "' + secrets.token_hex(32) + '";\n').encode()
        if preserved.exists():
            self.assertEqual(hashlib.sha256(content).hexdigest(), '3161dd051aea31110ea3b916d30471327bed739fd0b3b800e2e680df9a6733f3')
        release = self.root / 'alias'
        target = release / 'node_modules/synthetic/index.js'
        target.parent.mkdir(parents=True)
        target.write_bytes(content)
        (release / 'alias.js').symlink_to('node_modules/synthetic/index.js')
        (release / 'main.js').write_text("console.log(Boolean(require('./alias.js').api_key));\n")
        native = subprocess.run([str(NODE), str(release / 'main.js')], capture_output=True, check=False)
        self.assertEqual((native.returncode, native.stdout), (0, b'true\n'))
        with self.assertRaisesRegex(ValueError, 'unmatched findings'):
            self.check(release)

    def test_copied_public_value_cannot_hide_at_another_inventory_path(self):
        content = ('const api_key = "' + secrets.token_hex(32) + '";\n').encode()
        with tarfile.open(self.archive, 'w:gz') as tar:
            member = tarfile.TarInfo('package/original.js')
            member.size = len(content)
            tar.addfile(member, io.BytesIO(content))
        gate.ARCHIVE_SHA256 = gate.sha256(self.archive)
        for index, relative in enumerate(PATHS):
            with self.subTest(path=relative):
                release = self.root / ('copy-' + str(index))
                target = release / relative
                target.parent.mkdir(parents=True)
                target.write_bytes(content)
                with self.assertRaisesRegex(ValueError, 'unmatched findings'):
                    self.check(release)

    def test_file_boundaries_do_not_create_synthetic_findings(self):
        release = self.root / 'boundaries'
        release.mkdir()
        (release / 'a.js').write_bytes(b'api_key = "')
        (release / 'b.js').write_bytes(secrets.token_hex(32).encode() + b'";\n')
        self.assertEqual(self.check(release)['total'], 0)

    def test_native_coverage_receipt_tampering_fails_closed(self):
        from unittest.mock import patch
        import sys
        release = self.root / 'receipt'
        release.mkdir()
        (release / 'fixture.js').write_text('console.log("ordinary");\n')
        inventory = gate.inventory_candidate(release)
        adapter = os.environ['GITLEAKS_INVENTORY']
        changes = (
            "out['manifest_sha256']='0'*64",
            "out['config_sha256']='0'*64",
            "out['scanned_files']=0",
            "out['scanned_bytes']=0",
            "out['findings']=[{'File':'not-in-inventory.js'}]",
        )
        for index, change in enumerate(changes):
            with self.subTest(change=change):
                wrapper = self.root / ('receipt-adapter-' + str(index))
                wrapper.write_text('#!' + sys.executable + '\nimport sys, subprocess, json\n'
                    + 'p=subprocess.run([' + repr(adapter) + '],input=sys.stdin.buffer.read(),capture_output=True)\n'
                    + 'assert p.returncode==0\nout=json.loads(p.stdout)\n' + change + '\n'
                    + 'print(json.dumps(out))\nsys.exit(1 if out["findings"] else 0)\n')
                wrapper.chmod(0o700)
                with patch.dict(os.environ, {'GITLEAKS_INVENTORY': str(wrapper)}):
                    with self.assertRaisesRegex(ValueError, 'coverage|inventory'):
                        gate.scan_inventory(SCANNER, release, BASE / 'gitleaks-default.toml', inventory)
        with patch.dict(os.environ, {}, clear=False):
            del os.environ['GITLEAKS_INVENTORY']
            with self.assertRaisesRegex(ValueError, 'missing pinned'):
                gate.scan_inventory(SCANNER, release, BASE / 'gitleaks-default.toml', inventory)

    def test_native_findings_preserve_exact_original_occurrence_fields(self):
        import json
        release = self.root / 'locations'
        release.mkdir()
        content = ('// multibyte context: é\nconst api_key = "' + secrets.token_hex(32) + '";\n').encode()
        target = release / 'fixture.js'
        target.write_bytes(content)
        ordinary = subprocess.run(gate.scanner_command(SCANNER, target, BASE / 'gitleaks-default.toml'), capture_output=True, check=False)
        self.assertEqual(ordinary.returncode, 1)
        rows = gate.scan_inventory(SCANNER, release, BASE / 'gitleaks-default.toml', gate.inventory_candidate(release))
        reference = json.loads(ordinary.stdout)
        self.assertEqual(len(rows), 1)
        self.assertEqual(len(reference), 1)
        for field in ('RuleID', 'Match', 'Secret', 'StartLine', 'EndLine', 'StartColumn', 'EndColumn'):
            self.assertEqual(rows[0][field], reference[0][field], field)
        self.assertEqual(rows[0]['File'], 'fixture.js')

    def test_public_exact_dependency_and_binary_bytes_can_pass(self):
        content = b'\x7fELF\x00\x00\n' + ('api_key = "' + secrets.token_hex(32) + '";\n').encode()
        relative = 'node_modules/synthetic/fixture.bin'
        release = self.root / 'public-positive'
        target = release / relative
        target.parent.mkdir(parents=True)
        target.write_bytes(content)
        with tarfile.open(self.archive, 'w:gz') as tar:
            member = tarfile.TarInfo('package/' + relative)
            member.size = len(content)
            tar.addfile(member, io.BytesIO(content))
        gate.ARCHIVE_SHA256 = gate.sha256(self.archive)
        result = self.check(release)
        self.assertGreater(result['total'], 0)
        self.assertEqual(result['total'], result['public_archive'])


if __name__ == '__main__':
    unittest.main()
