#!/usr/bin/env python3
import importlib.util
import hashlib
import json
import os
from pathlib import Path
import sqlite3
import tempfile
import unittest

spec = importlib.util.spec_from_file_location("state_guard", os.environ["STATE_GUARD"])
assert spec is not None and spec.loader is not None
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)


class StateGuardTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp(prefix="omni-state-guard-"))
        self.state = self.root / "state"
        self.state.mkdir(mode=0o700)
        self.db = self.state / "storage.sqlite"
        c = sqlite3.connect(self.db)
        for table in module.REQUIRED_TABLES:
            c.execute(f'CREATE TABLE "{table}" (id INTEGER)')
        c.execute('INSERT INTO "api_keys" VALUES (1)')
        c.execute('INSERT INTO "_omniroute_migrations" VALUES (1)')
        c.commit()
        c.close()
        self.db.chmod(0o600)
        self.env = self.state / ".env"
        self.env.write_text("STORAGE_ENCRYPTION_KEY=synthetic-only", encoding="utf-8")
        self.env.chmod(0o600)
        self.receipt = self.root / "receipt.json"
        self.data = {"version": 1, "release_nar_hash": "fixture-hash", "source_fenced": True, "integrity_verified": True,
                     "database": self.identity(self.db), "encryption_material": self.identity(self.env),
                     "encryption_material_sha256": hashlib.sha256(self.env.read_bytes()).hexdigest()}
        self.write_receipt()

    @staticmethod
    def identity(path):
        s = path.stat()
        return {"device": s.st_dev, "inode": s.st_ino}

    def write_receipt(self):
        self.receipt.write_text(json.dumps(self.data), encoding="utf-8")
        self.receipt.chmod(0o600)

    def verify(self):
        module.verify(self.state, self.receipt, "fixture-hash", os.geteuid(), os.geteuid())

    def test_migrated_state_accepted(self):
        self.verify()

    def test_environment_override_is_rejected(self):
        env = {"HOME": str(self.state), "DATA_DIR": str(self.state), "OMNIROUTE_SERVER_HOST": "0.0.0.0",
               "PROVIDER_SAFETY_STOPS_TERMINAL": "true"}
        module.verify_environment(str(self.state), env)
        env["DATA_DIR"] = str(self.root)
        with self.assertRaises(ValueError): module.verify_environment(str(self.state), env)

    def test_wrong_release_rejected(self):
        self.data["release_nar_hash"] = "other"
        self.write_receipt()
        with self.assertRaises(ValueError): self.verify()

    def test_unfenced_source_rejected(self):
        self.data["source_fenced"] = False
        self.write_receipt()
        with self.assertRaises(ValueError): self.verify()

    def test_unverified_integrity_rejected(self):
        self.data["integrity_verified"] = False
        self.write_receipt()
        with self.assertRaises(ValueError): self.verify()

    def test_missing_key_rejected(self):
        self.env.rename(self.root / "preserved-env")
        with self.assertRaises(OSError): self.verify()

    def test_changed_key_file_rejected_even_same_inode(self):
        self.env.write_text("STORAGE_ENCRYPTION_KEY=wrong-synthetic-key", encoding="utf-8")
        with self.assertRaises(ValueError): self.verify()

    def test_empty_key_rejected_even_if_receipt_hash_matches(self):
        self.env.write_text("STORAGE_ENCRYPTION_KEY=", encoding="utf-8")
        self.data["encryption_material_sha256"] = hashlib.sha256(self.env.read_bytes()).hexdigest()
        self.write_receipt()
        with self.assertRaises(ValueError): self.verify()

    def test_replaced_database_rejected(self):
        self.db.rename(self.root / "preserved-original.sqlite")
        self.db.write_bytes(b"different")
        self.db.chmod(0o600)
        with self.assertRaises(ValueError): self.verify()

    def test_permissive_file_rejected(self):
        self.db.chmod(0o644)
        with self.assertRaises(ValueError): self.verify()

    def test_empty_auth_table_rejected(self):
        c = sqlite3.connect(self.db)
        c.execute("DELETE FROM api_keys")
        c.commit()
        c.close()
        with self.assertRaises(ValueError): self.verify()

    def test_corrupt_database_rejected(self):
        self.db.write_bytes(b"not a database")
        with self.assertRaises(sqlite3.DatabaseError): self.verify()


if __name__ == "__main__":
    unittest.main()
