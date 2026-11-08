#!/usr/bin/env python3
"""Fail closed unless the selected migrated database matches a root-owned receipt."""
import hashlib
import hmac
import json
import os
from pathlib import Path
import sqlite3
import stat
import sys

REQUIRED_TABLES = {"api_keys", "provider_connections", "key_value", "_omniroute_migrations"}
RECEIPT_VERSION = 2
MOUNTINFO = Path("/proc/self/mountinfo")


def filesystem_of(info, mountinfo: Path = MOUNTINFO) -> str:
    """The filesystem holding a file, as "<fstype>:<mount source>" (e.g. "zfs:rpool/var").

    The device number (st_dev) is NOT an identity: the kernel assigns it when a filesystem is
    mounted, and on ZFS it changed across a reboot, which locked the service out of its own
    state. The mount source is stable (a dataset name or a device path) and a different or
    renamed dataset still fails closed.
    """
    number = f"{os.major(info.st_dev)}:{os.minor(info.st_dev)}"
    found = set()
    for line in mountinfo.read_text(encoding="utf-8").splitlines():
        fields = line.split()
        if len(fields) < 7 or fields[2] != number or "-" not in fields[6:]:
            continue
        tail = fields[fields.index("-", 6) + 1:]
        if len(tail) >= 2:
            found.add(f"{tail[0]}:{tail[1]}")
    if len(found) != 1:
        raise ValueError(f"cannot identify the filesystem of device {number}")
    return found.pop()


def identity(info, mountinfo: Path = MOUNTINFO) -> dict:
    return {"filesystem": filesystem_of(info, mountinfo), "inode": info.st_ino}


def checked_file(path: Path, owner: int, allowed_mode: int):
    info = path.lstat()
    if not stat.S_ISREG(info.st_mode) or info.st_uid != owner or stat.S_IMODE(info.st_mode) & ~allowed_mode:
        raise ValueError(f"unsafe or unexpected file: {path.name}")
    return info


def verify(state: Path, receipt_path: Path, expected_release: str, service_uid: int, receipt_owner: int = 0,
           mountinfo: Path = MOUNTINFO):
    state_info = state.lstat()
    if not stat.S_ISDIR(state_info.st_mode) or state_info.st_uid != service_uid or stat.S_IMODE(state_info.st_mode) & 0o077:
        raise ValueError("state directory ownership or permissions invalid")
    checked_file(receipt_path, receipt_owner, 0o640)
    receipt = json.loads(receipt_path.read_text(encoding="utf-8"))
    if (receipt.get("version") != RECEIPT_VERSION or receipt.get("release_nar_hash") != expected_release
            or receipt.get("source_fenced") is not True or receipt.get("integrity_verified") is not True):
        raise ValueError("migration receipt does not authorize this release and fenced source")
    database = state / "storage.sqlite"
    db_info = checked_file(database, service_uid, 0o600)
    key_info = checked_file(state / ".env", service_uid, 0o600)
    for name, info in (("database", db_info), ("encryption_material", key_info)):
        if receipt.get(name) != identity(info, mountinfo):
            raise ValueError(f"{name} identity differs from migration receipt")
    if db_info.st_size == 0 or key_info.st_size == 0:
        raise ValueError("migrated database or encryption material is empty")
    env_bytes = (state / ".env").read_bytes()
    expected_digest = receipt.get("encryption_material_sha256")
    if not isinstance(expected_digest, str) or not hmac.compare_digest(hashlib.sha256(env_bytes).hexdigest(), expected_digest):
        raise ValueError("encryption material content does not match receipt")
    key_present = any(
        line.strip().startswith("STORAGE_ENCRYPTION_KEY=")
        and bool(line.strip().split("=", 2)[1].strip().strip("\"'"))
        for line in env_bytes.decode("utf-8").splitlines()
    )
    if not key_present:
        raise ValueError("encryption material lacks a key")
    connection = sqlite3.connect(database.as_uri() + "?mode=ro", uri=True, timeout=10)
    try:
        tables = {row[0] for row in connection.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        if not REQUIRED_TABLES.issubset(tables):
            raise ValueError("migrated database is missing required tables")
        for table in ("api_keys", "_omniroute_migrations"):
            if connection.execute(f'SELECT EXISTS(SELECT 1 FROM "{table}" LIMIT 1)').fetchone() != (1,):
                raise ValueError(f"migrated database has no {table} records")
    finally:
        connection.close()


def verify_environment(state: str, environment) -> None:
    required = {"HOME": state, "DATA_DIR": state, "OMNIROUTE_SERVER_HOST": "0.0.0.0",
                "PROVIDER_SAFETY_STOPS_TERMINAL": "true"}
    if any(environment.get(key) != value for key, value in required.items()):
        raise ValueError("effective environment contradicts the managed service contract")
    if environment.get("STORAGE_ENCRYPTION_KEY"):
        raise ValueError("service environment overrides migrated encryption material")


def main():
    try:
        if len(sys.argv) != 4:
            raise ValueError("expected state directory, receipt path, and release identity")
        state = sys.argv[1]
        verify_environment(state, os.environ)
        verify(Path(state), Path(sys.argv[2]), sys.argv[3], os.geteuid())
        print("migrated_state_preflight=pass")
    except (OSError, ValueError, sqlite3.Error, json.JSONDecodeError) as error:
        print(f"OmniRoute migration preflight: {error}", file=sys.stderr)
        sys.exit(1)


if __name__ == "__main__":
    main()
