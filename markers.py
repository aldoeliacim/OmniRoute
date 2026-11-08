#!/usr/bin/env python3
"""Count minification-stable markers in compiled server chunks of two release roots."""
import os
import sys
from pathlib import Path

MARKERS = {
    "keepalive_anchor": b"Upstream stream failed before completion.",
    "response.failed_literal": b'"response.failed"',
    "rr_quality_anchor": b"returned 200 but failed quality check",
    "safety_rejection_class": b'"safety_rejection"',
    "provider_safety_rejection": b'"provider_safety_rejection"',
}


def scan(root: Path):
    totals = {k: 0 for k in MARKERS}
    files = {k: 0 for k in MARKERS}
    for r, _, fs in os.walk(root / "dist"):
        for f in fs:
            if not f.endswith(".js"):
                continue
            data = (Path(r) / f).read_bytes()
            for k, m in MARKERS.items():
                c = data.count(m)
                totals[k] += c
                files[k] += bool(c)
    return totals, files


for root in sys.argv[1:]:
    t, f = scan(Path(root))
    print(Path(root).name, {k: f"{t[k]} in {f[k]} files" for k in MARKERS})
