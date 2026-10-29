#!/usr/bin/env python3
import importlib.util
import os
from pathlib import Path, PurePosixPath
import tempfile
import unittest

spec = importlib.util.spec_from_file_location("relocate", os.environ["RELOCATE_SCRIPT"])
assert spec is not None and spec.loader is not None
relocate = importlib.util.module_from_spec(spec)
spec.loader.exec_module(relocate)


class RelocationTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp(prefix="omni-relocate-test-"))
        (self.root / "bin").mkdir()
        (self.root / "bin/target").write_text("fixture", encoding="utf-8")
        self.prefix = PurePosixPath("/source/state")

    def test_absolute_relocation_and_idempotence(self):
        link = self.root / "bin/tool"
        link.symlink_to("/source/state/bin/target")
        self.assertEqual(relocate.apply(self.root, self.prefix), (1, 1))
        self.assertEqual(os.readlink(link), "target")
        self.assertEqual(relocate.apply(self.root, self.prefix), (1, 0))
        self.assertEqual(link.read_text(), "fixture")

    def test_prevalidate_all_before_modifying_any_link(self):
        good = self.root / "bin/a"
        good.symlink_to("/source/state/bin/target")
        (self.root / "bin/z").symlink_to("/etc/passwd")
        with self.assertRaises(ValueError):
            relocate.apply(self.root, self.prefix)
        self.assertEqual(os.readlink(good), "/source/state/bin/target")

    def test_relative_escape_is_rejected(self):
        (self.root / "bin/bad").symlink_to("../../outside")
        with self.assertRaises(ValueError):
            relocate.plan(self.root, self.prefix)

    def test_dangling_is_rejected(self):
        (self.root / "bin/bad").symlink_to("missing")
        with self.assertRaises(ValueError):
            relocate.plan(self.root, self.prefix)

    def test_absolute_traversal_is_rejected(self):
        (self.root / "bin/bad").symlink_to("/source/state/../outside")
        with self.assertRaises(ValueError):
            relocate.plan(self.root, self.prefix)

    def test_in_tree_relative_link_is_preserved(self):
        link = self.root / "bin/link"
        link.symlink_to("target")
        self.assertEqual(relocate.apply(self.root, self.prefix), (1, 0))
        self.assertEqual(os.readlink(link), "target")

    def test_source_prefix_traversal_is_rejected(self):
        with self.assertRaises(ValueError):
            relocate.plan(self.root, PurePosixPath("/source/../other"))


if __name__ == "__main__":
    unittest.main()
