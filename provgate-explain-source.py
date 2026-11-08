#!/usr/bin/env python3
"""Hash-only: groups the gate still leaves unmatched WITH the source anchor.
Usage: <verifier> <gitleaks> <release> <tgz> <source-dir>"""
import hashlib, importlib.util, json, subprocess, sys
from pathlib import Path

spec = importlib.util.spec_from_file_location('g', sys.argv[1])
g = importlib.util.module_from_spec(spec)  # type: ignore[arg-type]
spec.loader.exec_module(g)  # type: ignore[union-attr]
gl, release, tgz, src = sys.argv[2], Path(sys.argv[3]).resolve(), Path(sys.argv[4]), g.SourceTree(sys.argv[5])
rows = json.loads(subprocess.run([gl, 'dir', str(release), '--no-banner', '--redact=0', '--report-format=json',
                                  '--report-path=-', '--timeout=1700'], stdout=subprocess.PIPE,
                                 stderr=subprocess.DEVNULL).stdout)
members = list(g.archive_members(tgz))
print('total/public/unknown', g.classify(rows, members, release, src))
seen = set()
for r in rows:
    grp = (str(Path(r['File']).relative_to(release)), r['Secret'])
    if grp in seen:
        continue
    seen.add(grp)
    if g.classify([r], members, release, src)[2]:
        v = r['Secret']
        print('UNMATCHED', hashlib.sha256(v.encode()).hexdigest()[:12], r['RuleID'], f'len={len(v)}', grp[0],
              'maps=' + ','.join(g.source_paths(grp[0])))
