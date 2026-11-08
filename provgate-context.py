#!/usr/bin/env python3
"""Show where a flagged value sits, with the value MASKED, and which public source files hold it.
Usage: <gitleaks> <release> <relpath> <value-sha256-prefix> <source-dir>"""
import hashlib, json, subprocess, sys
from pathlib import Path

gl, release, rel, prefix, src = sys.argv[1], Path(sys.argv[2]).resolve(), sys.argv[3], sys.argv[4], Path(sys.argv[5])
res = subprocess.run([gl, 'dir', str(release / rel), '--no-banner', '--redact=0', '--report-format=json',
                      '--report-path=-'], stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
for r in json.loads(res.stdout or b'[]'):
    v = r['Secret']
    if not hashlib.sha256(v.encode()).hexdigest().startswith(prefix):
        continue
    data = (release / rel).read_text(errors='replace')
    i = data.find(v)
    ctx = (data[max(0, i - 120):i] + '<<VALUE len=%d>>' % len(v) + data[i + len(v):i + len(v) + 80]).replace('\n', ' ')
    print('context:', ctx)
    print('shape:', ''.join('a' if c.isalpha() else 'd' if c.isdigit() else c for c in v))
    hits = [str(p.relative_to(src)) for p in src.rglob('*') if p.is_file() and p.stat().st_size < 4_000_000
            and v.encode() in p.read_bytes()]
    print('public source files containing it:', hits[:10], 'total', len(hits))
    break
