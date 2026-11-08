#!/usr/bin/env python3
"""Whole-tree comparison of an assembled release with the deployed reference.
Reports file-set and content differences (paths only), with Next build-ID path
normalization so a renamed static/<buildId>/ directory is matched as the same path."""
import hashlib
import json
import os
import sys
from pathlib import Path

a_root, b_root = Path(sys.argv[1]), Path(sys.argv[2])


def build_id(root: Path) -> str:
    return (root / "dist/.build/next/BUILD_ID").read_text().strip()


def inventory(root: Path) -> dict[str, str]:
    bid = build_id(root)
    inv = {}
    for r, dirs, files in os.walk(root):
        for name in files + [d for d in dirs if (Path(r) / d).is_symlink()]:
            p = Path(r) / name
            rel = os.path.relpath(p, root).replace(bid, "<BUILD_ID>")
            if p.is_symlink():
                inv[rel] = "link:" + os.readlink(p)
            else:
                h = hashlib.sha256()
                with open(p, "rb") as f:
                    for c in iter(lambda: f.read(1 << 20), b""):
                        h.update(c)
                inv[rel] = h.hexdigest()
        dirs[:] = [d for d in dirs if not (Path(r) / d).is_symlink()]
    return inv


a, b = inventory(a_root), inventory(b_root)
only_a, only_b = sorted(set(a) - set(b)), sorted(set(b) - set(a))
differ = sorted(k for k in set(a) & set(b) if a[k] != b[k])
print(json.dumps({"files_a": len(a), "files_b": len(b), "only_a": len(only_a), "only_b": len(only_b),
                  "content_differs": len(differ),
                  "node_modules_differs": sum(1 for k in differ if k.startswith("node_modules/"))}))
for k in only_a:
    print("  ONLY_ASSEMBLED", k)
for k in only_b:
    print("  ONLY_DEPLOYED ", k)
for k in differ:
    print("  DIFF          ", k)
