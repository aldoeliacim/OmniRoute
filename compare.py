#!/usr/bin/env python3
"""Compare packed release file sets. Usage: compare.py <lane-dir> <reference-root> [<other-lane>]
Prints only paths/counts/hash prefixes. Reads `npm pack --dry-run --json` from the lane."""
import hashlib
import json
import os
import sys
from pathlib import Path


def packed(lane: Path) -> list[str]:
    text = (lane / "pack_list.log").read_text()
    start = text.index("[")
    return sorted(f["path"] for f in json.loads(text[start:])[0]["files"])


def digest(p: Path) -> str | None:
    if p.is_symlink():
        return "link:" + os.readlink(p)
    if not p.is_file():
        return None
    h = hashlib.sha256()
    with open(p, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


lane = Path(sys.argv[1])
ref = Path(sys.argv[2])
files = packed(lane)
src = lane / "source"
missing, differ = [], []
for rel in files:
    a, b = digest(src / rel), digest(ref / rel)
    if b is None:
        missing.append(rel)
    elif a != b:
        differ.append(rel)
print(json.dumps({"lane": lane.name, "reference": str(ref), "packed_files": len(files),
                  "absent_in_reference": len(missing), "content_differs": len(differ)}))
for rel in missing[:15]:
    print("  ABSENT", rel)
for rel in differ:
    print("  DIFF  ", rel)
