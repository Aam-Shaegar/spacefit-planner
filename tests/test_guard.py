import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

GUARD = Path(__file__).resolve().parents[1] / "scripts" / "guard.py"


class GuardTest(unittest.TestCase):
    def test_index_checks_staged_content_and_older_commits(self):
        with tempfile.TemporaryDirectory() as root:

            def git(*args):
                subprocess.run(["git", *args], cwd=root, check=True, capture_output=True)

            def check(scope):
                return subprocess.run(
                    [sys.executable, GUARD, scope], cwd=root, capture_output=True
                ).returncode

            git("init", "-b", "main")
            path = Path(root) / "sample.py"
            path.write_bytes(GUARD.read_bytes())
            git("add", "sample.py")
            self.assertEqual(check("index"), 0)
            path.write_text('symbol = "# в строке"')
            git("add", "sample.py")
            self.assertEqual(check("index"), 0)
            path.write_text('value = "ghp_' + "x" * 36 + '"')
            git("add", "sample.py")
            path.write_text("value = 2")
            self.assertNotEqual(check("index"), 0)
            git(
                "-c",
                "user.name=Test",
                "-c",
                "user.email=test@example.invalid",
                "commit",
                "-m",
                "fixture",
            )
            git("add", "sample.py")
            self.assertNotEqual(check("history"), 0)
            self.assertEqual(check("index"), 0)
            (Path(root) / ".env").write_text("DEMO=")
            git("add", "-f", ".env")
            self.assertNotEqual(check("index"), 0)
