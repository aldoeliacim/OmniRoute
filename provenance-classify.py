#!/usr/bin/env python3
"""Classify every gitleaks detector value in a release by where it is PUBLIC.

Values are held in memory only; output carries sha256 prefixes, lengths, rules and counts.
Usage: provenance-classify.py <gitleaks> <release> <npm-tgz> <public-src-dir> <deps-node_modules>
  public-src-dir: `git archive` of a commit published on the public upstream repo
  deps-node_modules: the `npm ci` tree of the same lockfile (registry tarballs)
"""
import hashlib, json, os, subprocess, sys, tarfile, tempfile
from collections import defaultdict
from pathlib import Path

scanner, release, tgz, src, deps = sys.argv[1], Path(sys.argv[2]).resolve(), sys.argv[3], Path(sys.argv[4]), Path(sys.argv[5])

with tempfile.TemporaryDirectory() as td:
    report = Path(td) / "r.json"
    rc = subprocess.run([scanner, "dir", str(release), "--no-banner", "--redact=0", "--report-format", "json",
                         "--report-path", str(report), "--exit-code", "0", "--log-level", "error"],
                        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL).returncode
    findings = json.loads(report.read_text())
values = defaultdict(lambda: {"rules": set(), "files": set()})
for f in findings:
    v = f["Secret"].encode()
    values[v]["rules"].add(f["RuleID"]); values[v]["files"].add(os.path.relpath(f["File"], release))
print(f"scanner_rc={rc} findings={len(findings)} distinct_values={len(values)}")


def blobs_tgz():
    with tarfile.open(tgz, "r:gz") as a:
        for m in a:
            if m.isfile():
                yield a.extractfile(m).read()


def blobs_dir(root):
    for dp, dn, fn in os.walk(root, followlinks=False):
        for n in fn:
            p = os.path.join(dp, n)
            if os.path.islink(p) or not os.path.isfile(p) or os.path.getsize(p) > 64 << 20:
                continue
            with open(p, "rb") as fh:
                yield fh.read()


def present(blobs):
    hit = set(); todo = set(values)
    for data in blobs:
        for v in [v for v in todo if v in data]:
            hit.add(v); todo.discard(v)
        if not todo:
            break
    return hit

in_npm = present(blobs_tgz())
in_src = present(blobs_dir(src))
in_deps = present(blobs_dir(deps))
cls = defaultdict(list)
for v, meta in values.items():
    k = "npm-3.8.52" if v in in_npm else "public-upstream-source" if v in in_src else "public-npm-dependency" if v in in_deps else "NOWHERE-PUBLIC"
    cls[k].append((v, meta))
for k in ("npm-3.8.52", "public-upstream-source", "public-npm-dependency", "NOWHERE-PUBLIC"):
    print(f"{k}: distinct={len(cls[k])} occurrences_files={sum(len(m['files']) for _, m in cls[k])}")
for v, meta in cls["NOWHERE-PUBLIC"]:
    print("NOWHERE", hashlib.sha256(v).hexdigest()[:12], f"len={len(v)}", sorted(meta["rules"]), sorted(meta["files"])[:3])
