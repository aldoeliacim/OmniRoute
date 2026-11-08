#!/usr/bin/env python3
"""Explain the NOWHERE-PUBLIC detector values without emitting them.
For each: rule, the matched key/context with the value masked, the value's character shape,
and whether a normalized form (escape sequences decoded/encoded) exists in public sources.
Usage: provenance-explain.py <gitleaks> <release> <npm-tgz> <public-src> <deps> <hash-prefix>...
"""
import codecs, hashlib, json, os, re, subprocess, sys, tarfile, tempfile
from pathlib import Path

scanner, release, tgz, src, deps = sys.argv[1], Path(sys.argv[2]).resolve(), sys.argv[3], Path(sys.argv[4]), Path(sys.argv[5])
want = set(sys.argv[6:])
with tempfile.TemporaryDirectory() as td:
    rep = Path(td) / "r.json"
    subprocess.run([scanner, "dir", str(release), "--no-banner", "--redact=0", "--report-format", "json",
                    "--report-path", str(rep), "--exit-code", "0", "--log-level", "error"],
                   stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    rows = json.loads(rep.read_text())

def shape(s):
    return re.sub(r"[A-Z]", "A", re.sub(r"[a-z]", "a", re.sub(r"[0-9]", "9", s)))

def variants(v):
    out = {v.encode()}
    try:
        out.add(codecs.decode(v, "unicode_escape").encode())
    except Exception:
        pass
    out.add(v.replace("\n", "\\n").encode()); out.add(v.replace("\\n", "\n").encode())
    return out

def corpus():
    with tarfile.open(tgz, "r:gz") as a:
        for m in a:
            f = a.extractfile(m) if m.isfile() else None
            if f is not None:
                yield "npm", m.name, f.read()
    for tag, root in (("src", src), ("deps", deps)):
        for dp, _, fn in os.walk(root):
            for n in fn:
                p = os.path.join(dp, n)
                if os.path.isfile(p) and not os.path.islink(p) and os.path.getsize(p) < 64 << 20:
                    yield tag, os.path.relpath(p, root), open(p, "rb").read()

seen = {}
for r in rows:
    v = r["Secret"]; h = hashlib.sha256(v.encode()).hexdigest()[:12]
    if h in want and h not in seen:
        seen[h] = (r, v)
hits = {h: [] for h in seen}
for tag, name, data in corpus():
    for h, (r, v) in seen.items():
        if len(hits[h]) < 2 and any(x in data for x in variants(v)):
            hits[h].append(f"{tag}:{name}")
for h, (r, v) in seen.items():
    ctx = r["Match"].replace(v, "<VALUE>")
    ctx = re.sub(r"[A-Za-z0-9+/=]{16,}", "<b64>", ctx)[:110]
    head = v.splitlines()[0][:40] if r["RuleID"] == "private-key" else ""
    print(h, r["RuleID"], f"len={len(v)}", f"shape={shape(v)[:24] if not head else head}",
          f"ctx={ctx!r}", f"file={os.path.relpath(r['File'], release)[-60:]}", f"normalized_public={hits[h] or 'none'}")
