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


def checked_file(path: Path, owner: int, allowed_mode: int):
    info = path.lstat()
    if not stat.S_ISREG(info.st_mode) or info.st_uid != owner or stat.S_IMODE(info.st_mode) & ~allowed_mode:
        raise ValueError(f"unsafe or unexpected file: {path.name}")
    return info


def verify(state: Path, receipt_path: Path, expected_release: str, service_uid: int, receipt_owner: int = 0):
    state_info = state.lstat()
    if not stat.S_ISDIR(state_info.st_mode) or state_info.st_uid != service_uid or stat.S_IMODE(state_info.st_mode) & 0o077:
        raise ValueError("state directory ownership or permissions invalid")
    checked_file(receipt_path, receipt_owner, 0o640)
    receipt = json.loads(receipt_path.read_text(encoding="utf-8"))
    if (receipt.get("version") != 1 or receipt.get("release_nar_hash") != expected_release
            or receipt.get("source_fenced") is not True or receipt.get("integrity_verified") is not True):
        raise ValueError("migration receipt does not authorize this release and fenced source")
    database = state / "storage.sqlite"
    db_info = checked_file(database, service_uid, 0o600)
    key_info = checked_file(state / ".env", service_uid, 0o600)
    for name, info in (("database", db_info), ("encryption_material", key_info)):
        if receipt.get(name) != {"device": info.st_dev, "inode": info.st_ino}:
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
