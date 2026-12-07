import os
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]


class PreswitchBackupIntegrity(unittest.TestCase):
    def run_backup(self, invalid):
        # Run the actual embedded backup worker, with only its source paths
        # relocated to disposable private data; no service or credential access.
        with tempfile.TemporaryDirectory(prefix='.backup-test-', dir=ROOT) as tmp:
            root = Path(tmp)
            source = root / 'source.sqlite'
            conn = sqlite3.connect(source)
            conn.execute('CREATE TABLE records (value INTEGER CHECK(value > 0))')
            if invalid:
                conn.execute('PRAGMA ignore_check_constraints=ON')
            conn.execute('INSERT INTO records VALUES (?)', (-1 if invalid else 1,))
            conn.commit()
            conn.close()
            envfile = root / 'synthetic.env'
            envfile.write_text('SYNTHETIC=1\n')
            script = (ROOT / 'preswitch.sh').read_text().split("<<'EOF'", 1)[1].split('\n', 1)[1].split('\nEOF', 1)[0]
            script = script.replace('/var/lib/omniroute/storage.sqlite', str(source))
            script = script.replace('/var/lib/omniroute/.env', str(envfile))
            dest = root / 'backup'
            result = subprocess.run([sys.executable, '-I', '-c', script, str(dest)],
                                    capture_output=True, text=True, timeout=15)
            return result, (dest / '.env').exists()

    def test_integrity_failure_rejects_real_sqlite_backup(self):
        result, env_copied = self.run_backup(True)
        self.assertNotEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertFalse(env_copied)

    def test_healthy_real_sqlite_backup_succeeds(self):
        result, env_copied = self.run_backup(False)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn('integrity ok', result.stdout)
        self.assertTrue(env_copied)


if __name__ == '__main__':
    unittest.main()
