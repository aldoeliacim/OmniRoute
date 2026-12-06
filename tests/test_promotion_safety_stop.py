import os
from pathlib import Path
import subprocess
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[1]


class PromotionSafetyStop(unittest.TestCase):
    def test_unit_wrapper_refuses_before_fetch(self):
        with tempfile.TemporaryDirectory(prefix="promotion-wrapper-") as tmp:
            root = Path(tmp)
            git = root / "git"
            git.write_text("#!/bin/sh\n: > \"$MARKER\"\nexit 1\n")
            git.chmod(0o755)
            env = os.environ.copy()
            env.update(CAND="a" * 40, LANE="fixture", NC=str(root / "nc"), NBASE="b" * 40,
                       TWIN="fixture", DEPS=str(root / "deps"), NIXMSG="fixture",
                       PATH=str(root) + os.pathsep + env.get("PATH", ""), MARKER=str(root / "called"))
            result = subprocess.run(["bash", str(ROOT / "promote-unit.sh")], env=env,
                                    capture_output=True, text=True, timeout=10)
            self.assertNotEqual(result.returncode, 0)
            self.assertIn("UNQUALIFIED_PROMOTION_DRIVER", result.stdout + result.stderr)
            self.assertFalse((root / "called").exists())

    def test_unqualified_historical_driver_refuses_before_side_effects(self):
        with tempfile.TemporaryDirectory(prefix="promotion-stop-") as tmp:
            root = Path(tmp)
            source = (ROOT / "promote.sh").read_text()
            source = source.replace("/home/hal/omniroute-live-release-20261102", str(root / "release"))
            source = source.replace("/home/hal/omniroute-safety-stop-release-20261101", str(root / "work"))
            source = source.replace("/home/hal/projects/OmniRoute", str(root / "repo"))
            script = root / "promote.sh"
            script.write_text(source)
            env = os.environ.copy()
            env.update(CAND="a" * 40, LANE="fixture", NC=str(root / "nc"), NBASE="b" * 40,
                       TWIN="fixture", DEPS=str(root / "deps"), NIXMSG="fixture")
            result = subprocess.run(["bash", str(script)], env=env, capture_output=True,
                                    text=True, timeout=10)
            self.assertNotEqual(result.returncode, 0)
            self.assertIn("UNQUALIFIED_PROMOTION_DRIVER", result.stdout + result.stderr)
            self.assertFalse((root / "release").exists())


if __name__ == "__main__":
    unittest.main()
