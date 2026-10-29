#!/usr/bin/env python3
import base64
import importlib.util
import json
import os
from pathlib import Path
import stat
import tempfile
import unittest

spec = importlib.util.spec_from_file_location("provision", os.environ["PROVISION_SCRIPT"])
assert spec is not None and spec.loader is not None
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)


class ProvisionTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp(prefix="omni-provision-test-"))
        self.target = self.root / "private"
        self.target.mkdir(mode=0o700)
        self.preview = self.root / "public-preview.json"
        self.preview.write_text(json.dumps({"version": 4, "routes": {}, "preview": {
            "previewModeId": "11" * 16, "previewModeSigningKey": "22" * 32,
            "previewModeEncryptionKey": "33" * 32}}), encoding="utf-8")
        self.actions = self.root / "public-actions.json"
        self.actions.write_text(json.dumps({"encryptionKey": base64.b64encode(bytes(32)).decode()}), encoding="utf-8")

    def call(self, directory=None):
        return module.provision(directory or self.target, self.preview, self.actions, os.getgid())

    def test_creation_permissions_and_nonreplacement(self):
        self.call()
        env = self.target / "environment"
        runtime = self.target / "prerender-manifest.json"
        self.assertEqual(stat.S_IMODE(env.stat().st_mode), 0o600)
        self.assertEqual(stat.S_IMODE(runtime.stat().st_mode), 0o640)
        before = (env.read_bytes(), runtime.read_bytes())
        public = json.loads(self.preview.read_text())
        private = json.loads(runtime.read_text())
        self.assertEqual(private["routes"], public["routes"])
        self.assertTrue(all(private["preview"][key] != public["preview"][key] for key in public["preview"]))
        with self.assertRaises(FileExistsError):
            self.call()
        self.assertEqual(before, (env.read_bytes(), runtime.read_bytes()))

    def test_directory_symlink_is_rejected(self):
        alias = self.root / "alias"
        alias.symlink_to(self.target, target_is_directory=True)
        with self.assertRaises(OSError):
            self.call(alias)

    def test_group_writable_directory_is_rejected(self):
        self.target.chmod(0o770)
        with self.assertRaises(PermissionError):
            self.call()
        self.assertFalse((self.target / "environment").exists())

    def test_invalid_reference_creates_no_files(self):
        self.preview.write_text("{}", encoding="utf-8")
        with self.assertRaises(ValueError):
            self.call()
        self.assertFalse((self.target / "environment").exists())


if __name__ == "__main__":
    unittest.main()
