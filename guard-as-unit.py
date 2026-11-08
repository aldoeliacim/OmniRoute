#!/usr/bin/env python3
"""Run the OmniRoute migration guard exactly as the unit's ExecStartPre would: same user,
same Environment=/EnvironmentFile= properties, read from the given system's unit file.
Prints only the guard rc and its last output line (fixed diagnostic strings).
Usage (root): guard-as-unit.py <system-path> <nar-hash>"""
import re
import subprocess
import sys
import uuid
from pathlib import Path

system, nar_hash = sys.argv[1], sys.argv[2]
unit = Path(system, "etc/systemd/system/omniroute.service").read_text()
props, guard = [], None
for line in unit.splitlines():
    if line.startswith(("Environment=", "EnvironmentFile=", "User=", "Group=", "WorkingDirectory=")):
        props += ["-p", line]
    if line.startswith("ExecStartPre=") and "check-migrated-state" in line:
        guard = line.removeprefix("ExecStartPre=").split()
if not guard:
    raise SystemExit("no guard ExecStartPre in unit")
guard = guard[:-1] + [nar_hash]  # same interpreter, script, state dir, receipt; hash under test
if not re.fullmatch(r"sha256-[A-Za-z0-9+/=]{44}", nar_hash):
    raise SystemExit("bad hash")
name = f"omniroute-guard-probe-{uuid.uuid4().hex[:8]}"
r = subprocess.run(["systemd-run", "--quiet", "--wait", "--pipe", "--collect", f"--unit={name}", *props, "--", *guard],
                   capture_output=True, text=True, check=False)
tail = (r.stdout + r.stderr).strip().splitlines()[-1:] or [""]
print(f"guard hash={nar_hash[:14]}… rc={r.returncode} last={tail[0][:160]}")
