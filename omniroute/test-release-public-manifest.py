#!/usr/bin/env python3
import importlib.util
import json
import os
from pathlib import Path
import tempfile
import unittest

spec = importlib.util.spec_from_file_location('manifest_guard', os.environ['MANIFEST_GUARD'])
assert spec is not None and spec.loader is not None
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)

class ManifestGuardTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp(prefix='omni-public-manifest-'))
        self.preview = self.root / 'dist/.build/next/prerender-manifest.json'
        self.actions = self.root / 'dist/.build/next/server/server-reference-manifest.json'
        self.preview.parent.mkdir(parents=True)
        self.actions.parent.mkdir(parents=True)
        self.write(self.preview, {'version': 4, 'routes': {'/fixture': {'value': 7}}, 'preview': {'previewModeId': 'a'*32, 'previewModeSigningKey': 'b'*64, 'previewModeEncryptionKey': 'c'*64}})
        self.write(self.actions, {'node': {'fixture': 1}, 'encryptionKey': 'sensitive-test-only'})

    def write(self, path, obj):
        path.write_text(json.dumps(obj), encoding='utf-8')

    def test_unsanitized_rejected(self):
        validate = module.validate if hasattr(module, 'validate') else module.audit
        with self.assertRaises(ValueError): validate(self.root)

    def test_sanitization_preserves_nonsecret_fields(self):
        beforep = json.loads(self.preview.read_text()); beforea = json.loads(self.actions.read_text())
        module.sanitize(self.root)
        module.validate(self.root)
        afterp = json.loads(self.preview.read_text()); aftera = json.loads(self.actions.read_text())
        self.assertEqual(beforep['routes'], afterp['routes'])
        self.assertEqual(beforep['version'], afterp['version'])
        self.assertEqual(beforea['node'], aftera['node'])

    def test_each_secret_field_fails_closed(self):
        module.sanitize(self.root)
        for target, field in ((self.preview,'previewModeId'), (self.preview,'previewModeSigningKey'), (self.preview,'previewModeEncryptionKey'), (self.actions,'encryptionKey')):
            obj = json.loads(target.read_text())
            original = json.loads(target.read_text())
            if target == self.preview: obj['preview'][field] = 'synthetic-other'
            else: obj[field] = 'synthetic-other'
            self.write(target,obj)
            with self.assertRaises(ValueError): module.validate(self.root)
            self.write(target,original)
        module.validate(self.root)

    def test_missing_or_extra_preview_fields_rejected(self):
        module.sanitize(self.root)
        obj = json.loads(self.preview.read_text()); obj['preview']['unexpected'] = 'synthetic'
        self.write(self.preview,obj)
        with self.assertRaises(ValueError): module.validate(self.root)

    def test_symlink_manifest_refused(self):
        module.sanitize(self.root)
        backup = self.root / 'existing-preserved-manifest.json'
        self.actions.rename(backup)
        self.actions.symlink_to(backup)
        with self.assertRaises(ValueError): module.validate(self.root)

if __name__ == '__main__': unittest.main()
