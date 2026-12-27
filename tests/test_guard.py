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

    def test_comments_after_code_and_delimiters_inside_strings(self):
        from scripts.guard import inspect

        for path, clean, comment in (
            ("schema.sql", "SELECT '--' AS phrase", "SELECT 'x' -- text"),
            ("schema.sql", "SELECT '/* hi */'", "SELECT 1 /* hi */"),
            ("compose.yaml", "origin: 'page #page'", "origin: text # page"),
            ("pyproject.toml", 'name = "tag #1"', 'name = "ok" # hi'),
            ("deploy/Dockerfile", 'RUN echo "#page"', "  # explanation"),
            ("web/index.html", '<a href="#top">Page</a>', "<!-- Page -->"),
            ("web/styles.css", 'a::before{content:"/*"}', "a { /* text */ }"),
            (".githooks/pre-commit", "#!/bin/sh\nset -eu", "#!/bin/sh\n# other"),
            ("scripts/test.py", 'x = "#123"', '"""Explanation"""'),
        ):
            with self.subTest(path=path, bad=comment):
                inspect(path, clean.encode())
                with self.assertRaises(ValueError):
                    inspect(path, comment.encode())

    def test_artifacts_and_unapproved_credentials(self):
        from scripts.guard import inspect

        for path in (
            ".codex/session.txt",
            "web/test-results/case/out.json",
            "local/.ssh/config",
            "keys/fixture.pfx",
            "foo.arrow",
            "ui/.cache/out",
            "tmp/notes",
            "data/model.json",
            "dump.tar.zst",
            ".coverage",
            "web/playwright-report/index.html",
        ):
            with self.subTest(path=path), self.assertRaises(ValueError):
                inspect(path, b"1")
        for piece in (
            "#login=" + "x" * 35,
            "#share=" + "y" * 36,
            "X-Amz-Signature=" + "c" * 64,
            "Bearer " + "S" * 44,
        ):
            with self.assertRaises(ValueError):
                inspect("sample.md", piece.encode())

    def test_tag_message_and_tag_to_noncommit(self):
        with tempfile.TemporaryDirectory() as root:

            def git(*args):
                return subprocess.check_output(
                    ["git", "-c", "user.name=Test", "-c", "user.email=test@example.invalid", *args],
                    cwd=root,
                    text=True,
                ).strip()

            def check():
                return subprocess.run(
                    [sys.executable, GUARD, "history"], cwd=root, capture_output=True
                ).returncode

            git("init", "-b", "main")
            (Path(root) / "example.py").write_text("value = 1")
            git("add", "example.py")
            git("commit", "-m", "fixture")
            self.assertEqual(check(), 0)
            git("tag", "-a", "blocked", "-m", "ghp_" + "q" * 34)
            self.assertNotEqual(check(), 0)
            git("tag", "-d", "blocked")
            self.assertEqual(check(), 0)
            git("tag", "raw", git("rev-parse", "HEAD:example.py"))
            self.assertNotEqual(check(), 0)

    def test_archive_rejects_repeated_member_or_noncanonical_path(self):
        import warnings
        import zipfile

        from scripts.guard import archive

        with tempfile.TemporaryDirectory() as root:
            target = Path(root) / "source.zip"
            for names in (["sample", "sample"], ["a//b"], ["a/./b"], ["../c"], ["/root"]):
                with warnings.catch_warnings(), zipfile.ZipFile(target, "w") as data:
                    warnings.simplefilter("ignore", UserWarning)
                    for name in names:
                        data.writestr(name, b"example")
                with self.subTest(names=names), self.assertRaises(ValueError):
                    archive(target)
