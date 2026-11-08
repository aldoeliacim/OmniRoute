#!/usr/bin/env python3
"""Probe (hash-only output): do the proposed narrow classes cover the unmatched groups?"""
import hashlib, json, re, subprocess, sys, tarfile, tempfile
from pathlib import Path

scanner, release, tgz = sys.argv[1], Path(sys.argv[2]).resolve(), sys.argv[3]
with tempfile.TemporaryDirectory() as td:
    rep = Path(td) / "r.json"
    subprocess.run([scanner, "dir", str(release), "--no-banner", "--redact=0", "--report-format", "json",
                    "--report-path", str(rep), "--exit-code", "0", "--log-level", "error"],
                   stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    rows = json.loads(rep.read_text())
members = {}
with tarfile.open(tgz, "r:gz") as a:
    for m in a:
        f = a.extractfile(m) if m.isfile() else None
        if f is not None:
            members[m.name.removeprefix("package/")] = f.read()
CHUNK_DIRS = ("dist/.build/next/server/chunks/", "dist/.build/next/static/chunks/")
for r in rows:
    v = r["Secret"]; rel = str(Path(r["File"]).relative_to(release)); vb = v.encode()
    h = hashlib.sha256(vb).hexdigest()[:12]
    exact = vb in members.get(rel, b"")
    cdir = next((d for d in CHUNK_DIRS if rel.startswith(d)), None)
    reloc = bool(cdir) and any(k.startswith(cdir) and vb in d for k, d in members.items())
    m = re.fullmatch(r"[A-Za-z_$][\w$]{0,2}=[A-Za-z_$][\w$]{0,2}\.([A-Za-z_$][\w$]+)", v)
    assign = r["RuleID"] == "generic-api-key" and bool(m) and any(m.group(1).encode() in d for d in members.values())
    b64run = max((len(x) for x in re.findall(r"[A-Za-z0-9+/=]+", v)), default=0)
    pem = r["RuleID"] == "private-key" and b64run < 32
    print(h, r["RuleID"], "exact" if exact else "reloc" if reloc else "assign" if assign else "pem" if pem else
          ("preview" if rel == "dist/.build/next/server/preview-props.json" else "UNCOVERED"),
          f"b64run={b64run}" if r["RuleID"] == "private-key" else "", rel[-50:])
