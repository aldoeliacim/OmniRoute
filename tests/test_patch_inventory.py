import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / 'patch-inventory.py'


def git(repo, *args):
    return subprocess.check_output(['git', '-C', str(repo), *args], text=True).strip()


class InventoryTest(unittest.TestCase):
    def test_first_parent_deltas_and_test_membership_are_bound_to_immutable_commits(self):
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp)
            subprocess.run(['git', 'init', '-q', str(repo)], check=True)
            git(repo, 'config', 'user.email', 'fixture@example.invalid')
            git(repo, 'config', 'user.name', 'fixture')
            (repo / 'app.js').write_text('one\n')
            git(repo, 'add', '.')
            git(repo, 'commit', '-qm', 'base')
            base = git(repo, 'rev-parse', 'HEAD')
            (repo / 'app.js').write_text('two\n')
            (repo / 'widget.test.js').write_text('test\n')
            git(repo, 'add', '.')
            git(repo, 'commit', '-qm', 'patch')
            live = git(repo, 'rev-parse', 'HEAD')
            result = subprocess.run(['python3', '-B', str(SCRIPT), str(repo), base, live, base],
                                    text=True, capture_output=True, timeout=10)
            self.assertEqual(result.returncode, 0, result.stderr)
            value = json.loads(result.stdout)
            self.assertEqual(value['live'], live)
            self.assertEqual(value['comparison_commit'], base)
            self.assertEqual([p['commit'] for p in value['patches']], [live])
            self.assertEqual(value['patches'][0]['changed_paths'], ['app.js', 'widget.test.js'])
            self.assertEqual(value['patches'][0]['changed_test_paths'], ['widget.test.js'])
            self.assertEqual(value['verification'], 'not-run')

    def test_rejects_non_first_parent_base_and_non_full_commit(self):
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp)
            subprocess.run(['git', 'init', '-q', str(repo)], check=True)
            git(repo, 'config', 'user.email', 'fixture@example.invalid')
            git(repo, 'config', 'user.name', 'fixture')
            (repo / 'file').write_text('x')
            git(repo, 'add', '.')
            git(repo, 'commit', '-qm', 'base')
            commit = git(repo, 'rev-parse', 'HEAD')
            result = subprocess.run(['python3', '-B', str(SCRIPT), str(repo), 'HEAD', commit, commit],
                                    text=True, capture_output=True, timeout=10)
            self.assertNotEqual(result.returncode, 0)
            self.assertEqual(result.stdout, '')
            (repo / 'file').write_text('later')
            git(repo, 'commit', '-qam', 'later')
            later = git(repo, 'rev-parse', 'HEAD')
            result = subprocess.run(['python3', '-B', str(SCRIPT), str(repo), later, commit, commit],
                                    text=True, capture_output=True, timeout=10)
            self.assertNotEqual(result.returncode, 0)
            self.assertEqual(result.stdout, '')


if __name__ == '__main__':
    unittest.main()
