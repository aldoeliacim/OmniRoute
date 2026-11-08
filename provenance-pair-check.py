#!/usr/bin/env python3
"""For one unmatched group, confirm (by value hash only) that the mapped upstream member holds the
identical value, and compare the new chunk with its predecessor in the previous artifact.
Usage: provenance-pair-check.py <gitleaks> <new-release> <prev-release> <archive> <guard.py> <new-rel> <prev-rel> <upstream-rel>"""
import hashlib, importlib.util, json, subprocess, sys
from pathlib import Path
gl, new, prev, archive, guard_path, new_rel, prev_rel, up_rel = sys.argv[1:9]
spec = importlib.util.spec_from_file_location("guard", guard_path); guard = importlib.util.module_from_spec(spec); spec.loader.exec_module(guard)
def secrets_in(path):
    r = subprocess.run([gl, "dir", path, "--no-banner", "--redact=0", "--report-format=json", "--report-path=-"], stdout=subprocess.PIPE, stderr=subprocess.PIPE, check=False)
    return {(row.get("RuleID"), row["Secret"].encode()) for row in json.loads(r.stdout or b"[]")}
new_vals = secrets_in(str(Path(new, new_rel))); prev_vals = secrets_in(str(Path(prev, prev_rel)))
up = dict(guard.archive_members(archive)).get(up_rel)
for rule, v in sorted(new_vals):
    print(f"new value rule={rule} sha={hashlib.sha256(v).hexdigest()[:12]} in_upstream_{up_rel}={up is not None and v in up} in_prev_{prev_rel}={any(v == pv for _, pv in prev_vals)}")
a = Path(new, new_rel).read_bytes(); b = Path(prev, prev_rel).read_bytes()
print(f"sizes new={len(a)} prev={len(b)} identical={a == b}")
