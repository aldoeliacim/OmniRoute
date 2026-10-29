#!/usr/bin/env python3
import importlib.util
import os
from pathlib import Path
import tempfile
import unittest

spec = importlib.util.spec_from_file_location("release_audit", os.environ["RELEASE_AUDIT"])
assert spec is not None and spec.loader is not None
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)


class ReleaseAuditTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp(prefix="omni-release-audit-"))
        (self.root / "data").write_text("fixture", encoding="utf-8")

    def test_safe_relative_link(self):
        (self.root / "link").symlink_to("data")
        self.assertEqual(module.audit(self.root), (2, 1))

    def test_absolute_link_is_rejected(self):
        (self.root / "link").symlink_to(self.root / "data")
        with self.assertRaises(ValueError):
            module.audit(self.root)

    def test_dangling_link_is_rejected(self):
        (self.root / "link").symlink_to("missing")
        with self.assertRaises(ValueError):
            module.audit(self.root)

    def test_dotenv_is_rejected(self):
        (self.root / ".env.example").write_text("fixture", encoding="utf-8")
        with self.assertRaises(ValueError):
            module.audit(self.root)

    def test_outside_relative_link_is_rejected(self):
        (self.root / "link").symlink_to("../")
        with self.assertRaises(ValueError):
            module.audit(self.root)

    def test_fifo_is_rejected(self):
        os.mkfifo(self.root / "pipe")
        with self.assertRaises(ValueError):
            module.audit(self.root)


if __name__ == "__main__":
    unittest.main()
