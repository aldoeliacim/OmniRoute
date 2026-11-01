import json
import os
import signal
import sqlite3
import stat
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PROMOTE = ROOT / "promote.py"
FAKE = ROOT / "tests" / "fake_adapter.py"
OLD_NAR = "sha256-old-authorized="
NEW_NAR = "sha256-At3fnbHZyqDX/1zj4Gbo8lxOgozWLc9Xgsw4yJ96+h8="


def fsync_write(path: Path, data: str, mode=0o640):
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, mode)
    with os.fdopen(fd, "w") as f:
        f.write(data); f.flush(); os.fsync(f.fileno())
    dfd = os.open(path.parent, os.O_RDONLY | os.O_DIRECTORY)
    try: os.fsync(dfd)
    finally: os.close(dfd)


class PromotionTest(unittest.TestCase):
    def setUp(self):
        self.td = tempfile.TemporaryDirectory(prefix="omniroute-promote-")
        self.r = Path(self.td.name)
        (self.r / "etc").mkdir(); (self.r / "state").mkdir(); (self.r / "journal").mkdir()
        self.db = self.r / "state/storage.sqlite"
        c=sqlite3.connect(self.db)
        for name in ("api_keys","provider_connections","key_value","_omniroute_migrations"):
            c.execute(f'create table "{name}"(x)')
        c.execute('insert into api_keys values (1)'); c.execute('insert into _omniroute_migrations values (1)')
        c.commit(); c.close()
        self.key = self.r / "state/.env"; fsync_write(self.key, "STORAGE_ENCRYPTION_KEY=synthetic-not-a-secret\n", 0o600)
        self.receipt = self.r / "etc/migration-receipt.json"
        st_db, st_key = self.db.stat(), self.key.stat()
        import hashlib
        receipt = {"version": 1, "release_nar_hash": OLD_NAR, "source_fenced": True,
          "integrity_verified": True,
          "database": {"device": st_db.st_dev, "inode": st_db.st_ino},
          "encryption_material": {"device": st_key.st_dev, "inode": st_key.st_ino},
          "encryption_material_sha256": hashlib.sha256(self.key.read_bytes()).hexdigest()}
        fsync_write(self.receipt, json.dumps(receipt, sort_keys=True)+"\n")
        self.receipt.chmod(0o640)
        self.old_bytes = self.receipt.read_bytes()
        self.state = self.r / "adapter.json"
        self.state.write_text(json.dumps({"active": True, "system": "old-system", "service_nar": OLD_NAR,
            "starts": 0, "stops": 0, "unrelated": "running", "fail": ""}))

    def cmd(self, *extra):
        return [sys.executable, str(PROMOTE), "--receipt", str(self.receipt), "--database", str(self.db),
          "--encryption-material", str(self.key), "--journal-dir", str(self.r/"journal"),
          "--old-nar", OLD_NAR, "--new-nar", NEW_NAR, "--old-system", "old-system",
          "--new-system", "new-system", "--adapter", str(FAKE), "--adapter-state", str(self.state), *extra]

    def invoke(self, *extra): return subprocess.run(self.cmd(*extra), text=True, capture_output=True)
    def adapter(self): return json.loads(self.state.read_text())

    def test_success_exact_candidate_and_unrelated_untouched(self):
        p = self.invoke(); self.assertEqual(p.returncode, 0, p.stderr)
        self.assertEqual(json.loads(self.receipt.read_text())["release_nar_hash"], NEW_NAR)
        s=self.adapter(); self.assertTrue(s["active"]); self.assertEqual(s["system"], "new-system")
        self.assertEqual(s["service_nar"], NEW_NAR); self.assertEqual(s["unrelated"], "running")
        self.assertEqual(list((self.r/"journal").glob("*/before-receipt.json"))[0].read_bytes(), self.old_bytes)

    def test_each_failure_rolls_back_old_receipt_system_and_writer(self):
        for point in ("stop", "activate", "start", "ready"):
            with self.subTest(point=point):
                self.tearDown(); self.setUp()
                s=self.adapter(); s["fail"]=point; self.state.write_text(json.dumps(s))
                p=self.invoke(); self.assertNotEqual(p.returncode,0)
                self.assertEqual(self.receipt.read_bytes(), self.old_bytes)
                s=self.adapter(); self.assertTrue(s["active"]); self.assertEqual(s["system"],"old-system")
                self.assertEqual(s["service_nar"],OLD_NAR); self.assertEqual(s["unrelated"],"running")

    def test_fail_closed_for_receipt_mismatch_corruption_or_live_writer_drift(self):
        cases=("nar", "corrupt", "inactive")
        for case in cases:
            with self.subTest(case=case):
                self.tearDown(); self.setUp()
                if case=="nar":
                    d=json.loads(self.receipt.read_text()); d["release_nar_hash"]="wrong"; self.receipt.write_text(json.dumps(d))
                elif case=="corrupt": self.receipt.write_text("{")
                else:
                    s=self.adapter(); s["active"]=False; self.state.write_text(json.dumps(s))
                p=self.invoke(); self.assertNotEqual(p.returncode,0)
                self.assertEqual(self.adapter()["stops"],0)

    def test_real_signal_recovery_after_actual_mutation_boundaries(self):
        for pause, sig in (("after_stop", signal.SIGKILL), ("after_activate", signal.SIGKILL),
                           ("after_stop", signal.SIGTERM), ("after_activate", signal.SIGTERM)):
            with self.subTest(pause=pause, sig=sig):
                self.tearDown(); self.setUp()
                s=self.adapter(); s["pause"]=pause; self.state.write_text(json.dumps(s))
                proc=subprocess.Popen(self.cmd(),stdout=subprocess.PIPE,stderr=subprocess.PIPE,text=True)
                marker=Path(str(self.state)+".paused")
                for _ in range(200):
                    if marker.exists(): break
                    import time; time.sleep(.01)
                self.assertTrue(marker.exists(), "mutation boundary not reached")
                s=self.adapter(); s["pause"]=""; self.state.write_text(json.dumps(s))
                os.kill(proc.pid,sig); proc.wait(timeout=5); proc.communicate(timeout=1)
                s=self.adapter(); s["pause"]=""; self.state.write_text(json.dumps(s))
                if sig == signal.SIGKILL:
                    q=self.invoke("--recover"); self.assertEqual(q.returncode,0,q.stderr)
                else:
                    phases=[p.read_text().strip() for p in (self.r/"journal").glob("*/phase")]
                    self.assertEqual(phases,["committed"])
                self.assertEqual(self.receipt.read_bytes(),self.old_bytes)
                s=self.adapter(); self.assertTrue(s["active"]); self.assertEqual(s["system"],"old-system")
                self.assertEqual(s["service_nar"],OLD_NAR)

    def test_recovery_fails_closed_on_missing_or_corrupt_journal(self):
        self.assertNotEqual(self.invoke("--recover").returncode,0)
        d=self.r/"journal/bad"; d.mkdir(); (d/"phase").write_text("receipt-staged")
        self.assertNotEqual(self.invoke("--recover").returncode,0)

    def test_lock_prevents_concurrent_promotion(self):
        lock=self.r/"journal/promotion.lock"; lock.mkdir()
        self.assertNotEqual(self.invoke().returncode,0); self.assertEqual(self.adapter()["stops"],0)

    def test_installed_preflight_equivalent_executes_on_synthetic_db_and_key(self):
        checker=self.r/"check-migrated-state.py"
        checker.write_bytes(Path("/home/hal/omniroute-receipt-promotion-20261101/check-migrated-state.py").read_bytes())
        code=("import importlib.util,os,sys; s=importlib.util.spec_from_file_location('c',sys.argv[1]); "
          "m=importlib.util.module_from_spec(s); s.loader.exec_module(m); "
          "m.verify(m.Path(sys.argv[2]),m.Path(sys.argv[3]),sys.argv[4],os.getuid(),os.getuid())")
        p=subprocess.run([sys.executable,"-c",code,str(checker),str(self.r/"state"),str(self.receipt),OLD_NAR],text=True,capture_output=True)
        self.assertEqual(p.returncode,0,p.stderr)

    def tearDown(self): self.td.cleanup()

if __name__ == "__main__": unittest.main()
