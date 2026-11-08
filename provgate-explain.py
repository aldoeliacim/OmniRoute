#!/usr/bin/env python3
"""Hash-only: which groups does the candidate gate's classify() leave unmatched?"""
import hashlib, importlib.util, json, subprocess, sys
from pathlib import Path

spec = importlib.util.spec_from_file_location('g', sys.argv[1]); g = importlib.util.module_from_spec(spec); spec.loader.exec_module(g)
gl, release, tgz = sys.argv[2], Path(sys.argv[3]).resolve(), Path(sys.argv[4])
res = subprocess.run([gl, 'dir', str(release), '--no-banner', '--redact=0', '--report-format=json', '--report-path=-', '--timeout=1700'],
                     stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
rows = json.loads(res.stdout)
members = list(g.archive_members(tgz))
print('total/public/unknown', g.classify(rows, members, release))
print('preview keys matched in build:', sorted(g.build_preview_keys(release)))
seen = set()
for r in rows:
    grp = (str(Path(r['File']).relative_to(release)), r['Secret'])
    if grp in seen: continue
    seen.add(grp)
    if g.classify([r], members, release)[2]:
        v = r['Secret']
        print('UNMATCHED', hashlib.sha256(v.encode()).hexdigest()[:12], r['RuleID'], f'len={len(v)}', grp[0][-60:],
              'scope=' + ('yes' if g.relocation_scope(grp[0]) else 'no'),
              'assign=' + ('yes' if g.MINIFIED_ASSIGNMENT.fullmatch(v) else 'no'))
