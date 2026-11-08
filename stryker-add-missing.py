#!/usr/bin/env python3
"""Add every covering unit test that check-mutation-test-coverage --strict reports missing to
stryker.conf.json tap.testFiles, in sorted position, preserving the file's formatting.
Usage: stryker-add-missing.py <worktree>"""
import json, re, subprocess, sys

w = sys.argv[1]
# check-mutation-test-coverage enumerates tests with `git ls-files tests/unit`, so a new test that
# is not yet staged is invisible to it and would be reported missing only by the gate, after the
# commit. Mark untracked tests intent-to-add (no content is staged) so they are checked now.
untracked = subprocess.run(["git", "ls-files", "--others", "--exclude-standard", "tests/unit"],
                           cwd=w, capture_output=True, text=True, check=True).stdout.split()
if untracked:
    subprocess.run(["git", "add", "-N", "--", *untracked], cwd=w, check=True)
out = subprocess.run(["node", "scripts/check/check-mutation-test-coverage.mjs", "--strict"],
                     cwd=w, capture_output=True, text=True).stdout
missing = sorted(set(re.findall(r"^\s+\+ (tests/\S+)$", out, re.M)))
p = f"{w}/stryker.conf.json"
s = open(p).read()
tf = json.loads(s)["tap"]["testFiles"]
for new in missing:
    if new in tf:
        continue
    prev = max([x for x in tf if x < new] or [tf[0]])
    m = re.search(r'^(\s*)"' + re.escape(prev) + r'",\n', s, re.M)
    if m is None:
        sys.exit(f"cannot locate the anchor entry {prev!r} in {p}")
    s = s[: m.end()] + f'{m.group(1)}"{new}",\n' + s[m.end():]
    tf = json.loads(s)["tap"]["testFiles"]
json.loads(s)
open(p, "w").write(s)
print("added:", *missing, sep="\n  ") if missing else print("added: none (no covering test is missing)")
