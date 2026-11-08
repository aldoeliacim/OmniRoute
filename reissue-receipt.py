#!/usr/bin/env python3
"""Re-authorize the migrated OmniRoute state for a new release NAR hash.
Keeps every identity field; changes release_nar_hash and, when the target release's guard
expects receipt version 2, converts version-1 (device, inode) identities to the stable
(filesystem, inode) form. A conversion happens only when the legacy identities still match
the live files exactly, so it can never re-point the receipt at different files.
Saves the prior receipt (O_EXCL) for rollback.
Usage (root): reissue-receipt.py <expected-old-hash> <new-hash> <backup-path> [--version 2]"""
import importlib.util
import json
import os
import sys
from pathlib import Path

args = sys.argv[1:]
target_version = 1
if "--version" in args:
    i = args.index("--version")
    target_version = int(args[i + 1])
    del args[i:i + 2]
old_hash, new_hash, backup = args[0], args[1], Path(args[2])
if target_version not in (1, 2):
    raise SystemExit("unsupported receipt version")
receipt = Path(os.environ.get("OMNIROUTE_RECEIPT", "/etc/omniroute/migration-receipt.json"))
state = Path(os.environ.get("OMNIROUTE_STATE", "/var/lib/omniroute"))
files = {"database": state / "storage.sqlite", "encryption_material": state / ".env"}
info = receipt.stat()
raw = receipt.read_bytes()
data = json.loads(raw)
if data.get("release_nar_hash") != old_hash:
    raise SystemExit("receipt does not authorize the expected current release; refusing")

spec = importlib.util.spec_from_file_location("guard", Path(__file__).with_name("check-migrated-state.py"))
if spec is None or spec.loader is None:
    raise SystemExit("cannot load the migrated-state guard next to this script")
guard = importlib.util.module_from_spec(spec)
spec.loader.exec_module(guard)

current = data.get("version")
if current == 1:
    for name, path in files.items():
        st = os.lstat(path)
        if data.get(name) != {"device": st.st_dev, "inode": st.st_ino}:
            raise SystemExit(f"{name} no longer matches the receipt; refusing")
elif current == 2:
    for name, path in files.items():
        if data.get(name) != guard.identity(os.lstat(path)):
            raise SystemExit(f"{name} no longer matches the receipt; refusing")
else:
    raise SystemExit("unknown receipt version; refusing")
if current == 2 and target_version == 1:
    raise SystemExit("refusing to downgrade a receipt; restore the saved version-1 receipt instead")

fd = os.open(backup, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o640)
os.fchown(fd, info.st_uid, info.st_gid)
# O_CREAT mode is masked by umask (077 under sudo): set the receipt mode explicitly so the
# backup is restorable as-is (the guard requires 0640).
os.fchmod(fd, info.st_mode & 0o777)
with os.fdopen(fd, "wb") as f:
    f.write(raw)
    f.flush()
    os.fsync(f.fileno())
data["release_nar_hash"] = new_hash
if current == 1 and target_version == 2:
    data["version"] = 2
    for name, path in files.items():
        data[name] = guard.identity(os.lstat(path))
tmp = receipt.with_name(receipt.name + ".reissue.tmp")
fd = os.open(tmp, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o640)
os.fchown(fd, info.st_uid, info.st_gid)
os.fchmod(fd, 0o640)
with os.fdopen(fd, "w") as f:
    json.dump(data, f)
    f.flush()
    os.fsync(f.fileno())
os.replace(tmp, receipt)
dfd = os.open(receipt.parent, os.O_RDONLY | os.O_DIRECTORY)
try:
    os.fsync(dfd)
finally:
    os.close(dfd)
changed = sorted(k for k in data if json.loads(raw).get(k) != data[k])
print(json.dumps({"receipt_reissued": True, "version": data["version"], "changed_fields": changed}))
