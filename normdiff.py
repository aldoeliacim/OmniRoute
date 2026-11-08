#!/usr/bin/env python3
"""Normalize build-variant tokens and re-compare differing JS chunks.
Usage: normdiff.py <lane-dir> <reference-root> <compare-output>"""
import difflib
import re
import sys
from pathlib import Path

lane, ref, report = Path(sys.argv[1]), Path(sys.argv[2]), Path(sys.argv[3])
src = lane / "source"
build_id_new = (src / "dist/.build/next/BUILD_ID").read_text().strip()
build_id_old = (ref / "dist/.build/next/BUILD_ID").read_text().strip()
paths = [l.split("DIFF", 1)[1].strip() for l in report.read_text().splitlines() if l.strip().startswith("DIFF")]
chunks = [p for p in paths if p.endswith(".js") and "/chunks/" in p]


def norm(text: str) -> str:
    text = text.replace(build_id_new, "<BUILD_ID>").replace(build_id_old, "<BUILD_ID>")
    text = re.sub(r"/home/hal/omniroute-safety-stop-release-20261101/[a-z]+/source", "<ROOT>", text)
    text = re.sub(r"/cloud/hermes-dev/workspaces/omniroute-nix-20261029-package/parent-build-20261029-01/source", "<ROOT>", text)
    text = re.sub(r"\b(?:c00169897|866ff70adc|d1be065984)\b", "<SHA>", text)
    # Next.js server-action IDs are HMAC-derived from a per-build secret; they differ every build.
    text = re.sub(r'registerServerReference\)\((\w+),"[0-9a-f]{42}"', r'registerServerReference)(\1,"<ACTION_ID>"', text)
    text = re.sub(r'"[0-9a-f]{42}"', '"<ACTION_ID>"', text)
    return text


still = []
for p in chunks:
    a, b = norm((src / p).read_text(errors="replace")), norm((ref / p).read_text(errors="replace"))
    if a != b:
        still.append(p)
        if len(still) <= 4:
            sm = difflib.SequenceMatcher(None, a, b, autojunk=False)
            ops = [op for op in sm.get_opcodes() if op[0] != "equal"][:3]
            for tag, i1, i2, j1, j2 in ops:
                print(f"{p} {tag} new={a[max(0,i1-80):i2+80]!r}\n    old={b[max(0,j1-80):j2+80]!r}")
print(f"chunks_differing_raw={len(chunks)} chunks_differing_after_normalization={len(still)}")
for p in still:
    print("  STILL", p)
