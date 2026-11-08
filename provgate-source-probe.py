#!/usr/bin/env python3
"""Hash-only probe: are the gate's unmatched values present in the PUBLIC upstream source
file each built path comes from? Usage: <verifier> <gitleaks> <release> <tgz> <source-dir>"""
import hashlib, importlib.util, json, subprocess, sys
from pathlib import Path

spec = importlib.util.spec_from_file_location('g', sys.argv[1]); g = importlib.util.module_from_spec(spec); spec.loader.exec_module(g)
gl, release, tgz, src = sys.argv[2], Path(sys.argv[3]).resolve(), Path(sys.argv[4]), Path(sys.argv[5])
res = subprocess.run([gl, 'dir', str(release), '--no-banner', '--redact=0', '--report-format=json',
                      '--report-path=-', '--timeout=1700'], stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
rows = json.loads(res.stdout)
members = list(g.archive_members(tgz))


def source_candidates(rel):
    p = Path(rel)
    if p.parts[:2] == ('dist', 'docs'):
        return [Path(*p.parts[1:])]
    if p.parts[:2] == ('dist', 'open-sse') and p.suffix == '.js':
        stem = Path(*p.parts[1:]).with_suffix('')
        return [stem.with_suffix('.ts'), stem.with_suffix('.js')]
    return []


seen, stats = set(), {'in_source': 0, 'not_in_source': 0, 'no_mapping': 0}
for r in rows:
    rel = str(Path(r['File']).relative_to(release))
    grp = (rel, r['Secret'])
    if grp in seen:
        continue
    seen.add(grp)
    if not g.classify([r], members, release)[2]:
        continue
    cands = source_candidates(rel)
    if not cands:
        stats['no_mapping'] += 1
        print('NO-MAPPING', hashlib.sha256(r['Secret'].encode()).hexdigest()[:12], rel)
        continue
    hit = [c for c in cands if (src / c).is_file() and r['Secret'].encode() in (src / c).read_bytes()]
    key = 'in_source' if hit else 'not_in_source'
    stats[key] += 1
    if not hit:
        print('NOT-IN-SOURCE', hashlib.sha256(r['Secret'].encode()).hexdigest()[:12], r['RuleID'], rel, [str(c) for c in cands])
print(stats)
