#!/usr/bin/env python3
"""Explain a secret-provenance failure WITHOUT emitting detector values.

Runs the same gitleaks scan the flake gate runs, applies the guard's own classify()
logic, and for each unmatched (path, value) group prints only: release path, rule id,
occurrence count, a 12-char sha256 prefix of the value, and the upstream archive
members that contain the identical value bytes (paths only).
Usage: provenance-diagnose.py <gitleaks> <release> <archive> <guard.py>
"""
import hashlib
import importlib.util
import json
import subprocess
import sys
from pathlib import Path

scanner, release, archive, guard_path = sys.argv[1], Path(sys.argv[2]).resolve(), Path(sys.argv[3]), sys.argv[4]
spec = importlib.util.spec_from_file_location("guard", guard_path)
guard = importlib.util.module_from_spec(spec)
spec.loader.exec_module(guard)

result = subprocess.run([scanner, "dir", str(release), "--no-banner", "--redact=0",
                         "--report-format=json", "--report-path=-", "--timeout=1700"],
                        stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=1750, check=False)
findings = json.loads(result.stdout or b"[]")
members = list(guard.archive_members(archive))
total, public, unknown = guard.classify(findings, members, release)
print(f"scanner_rc={result.returncode} total={total} public={public} unmatched_groups={unknown}")

groups = {}
for row in findings:
    rel = Path(row["File"]).relative_to(release).as_posix()
    key = (rel, row["Secret"].encode("utf-8"))
    groups.setdefault(key, {"rules": set(), "n": 0})
    groups[key]["rules"].add(row.get("RuleID", "?"))
    groups[key]["n"] += 1

for (rel, value), info in sorted(groups.items()):
    expected = guard.REBUILT_PATHS.get(rel, rel)
    same_path = any(p == expected and value in data for p, data in members)
    if same_path:
        continue
    holders = sorted(p for p, data in members if value in data)
    digest = hashlib.sha256(value).hexdigest()[:12]
    print(f"UNMATCHED path={rel} rules={sorted(info['rules'])} n={info['n']} value_sha256={digest} "
          f"len={len(value)} upstream_holders={holders[:6]}{'...' if len(holders) > 6 else ''}")
