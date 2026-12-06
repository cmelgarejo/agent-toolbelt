"""Acceptance checks for project configuration initialization."""

import contextlib
import io
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from repo_init import run_init

CLI = Path(__file__).with_name("toolbelt.py")


class RepoInitTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.repo = Path(self.temp.name)
        subprocess.run(["git", "init", "-q"], cwd=self.repo, check=True)

    def tearDown(self):
        self.temp.cleanup()

    def cli(self, *args, cwd=None, code=0):
        result = subprocess.run([os.sys.executable, "-B", str(CLI), "init", "--repo", str(cwd or self.repo), *args],
                                cwd=self.repo, text=True, capture_output=True)
        self.assertEqual(result.returncode, code, result.stderr)
        return result.stdout, result.stderr

    def test_noninteractive_writes_real_configuration_and_is_idempotent(self):
        out, _ = self.cli("--yes", "--check", "test=python -m unittest", "--check", "lint=ruff check .",
                          "--harness", "implement=pi", "--skill", "ux=skills/ux.md",
                          "--phase-skill", "implement=ux")
        self.assertIn("Proposed changes", out)
        config = (self.repo / "atb.toml").read_text()
        self.assertIn('test = "python -m unittest"', config)
        self.assertIn('implement = "pi"', config)
        self.assertIn('ux = "skills/ux.md"', config)
        self.assertIn('implement = ["ux"]', config)
        subprocess.run([os.sys.executable, "-B", "-c",
                        f"import sys; from pathlib import Path; sys.path.insert(0, {str(CLI.parent)!r}); from skill_config import read_config; print(read_config(Path({str(self.repo / 'atb.toml')!r}))['checks']['test'])"], check=True)
        out, _ = self.cli("--yes", "--check", "test=python -m unittest", "--check", "lint=ruff check .",
                          "--harness", "implement=pi", "--skill", "ux=skills/ux.md",
                          "--phase-skill", "implement=ux")
        self.assertIn("No changes", out)

    def test_new_project_gets_bundled_skill_catalog(self):
        self.cli("--yes")
        from skill_config import read_config
        config = read_config(self.repo / "atb.toml")
        self.assertEqual(config["phase_skills"], {
            "explore": ["pstack"], "implement": ["impeccable", "caveman"], "verify": ["pstack"]})
        self.assertTrue(config["skills"]["pstack"].startswith("https://"))

    def test_finds_root_from_subdirectory_and_preserves_config_comments_and_other_keys(self):
        target = self.repo / "atb.toml"
        target.write_text('# project comment\n[workflows]\nrelease = ["test"] # keep me\n\n[checks]\ntest = "make test" # existing\n')
        subdir = self.repo / "nested" / "src"
        subdir.mkdir(parents=True)
        self.cli("--yes", "--harness", "implement=codex", cwd=subdir)
        value = target.read_text()
        self.assertIn("# project comment", value)
        self.assertIn('release = ["test"] # keep me', value)
        self.assertIn('test = "make test" # existing', value)
        self.assertIn('implement = "codex"', value)

    def test_invalid_toml_is_left_untouched(self):
        target = self.repo / "atb.toml"
        target.write_text("[checks\ntest = nope\n")
        before = target.read_bytes()
        _, err = self.cli("--yes", "--check", "test=make test", code=2)
        self.assertIn("atb.toml", err)
        self.assertEqual(target.read_bytes(), before)

    def test_interactive_cancel_does_not_write(self):
        answers = ["pytest"] + [""] * 20 + ["n"]
        output = io.StringIO()
        with patch("builtins.input", side_effect=answers), contextlib.redirect_stdout(output):
            self.assertEqual(run_init(["--repo", str(self.repo)]), 0)
        self.assertFalse((self.repo / "atb.toml").exists())
        self.assertIn("Cancelled", output.getvalue())

    def test_bad_skill_source_and_unknown_check_do_not_write(self):
        self.cli("--yes", "--skill", "unsafe=file.txt", code=2)
        self.assertFalse((self.repo / "atb.toml").exists())
        self.cli("--yes", "--check", "compile=make", code=2)
        self.assertFalse((self.repo / "atb.toml").exists())

    def test_disable_skill_removes_only_selected_phase_entry(self):
        target = self.repo / "atb.toml"
        target.write_text('[skills]\na = "a.md"\nb = "b.md"\n\n[phase_skills]\nimplement = ["a", "b"]\nreview = ["a"]\n')
        self.cli("--yes", "--disable-skill", "implement=a")
        from skill_config import read_config
        config = read_config(target)
        self.assertEqual(config["phase_skills"]["implement"], ["b"])
        self.assertEqual(config["phase_skills"]["review"], ["a"])

    def test_concurrent_edit_is_detected_before_replace(self):
        target = self.repo / "atb.toml"
        target.write_text("[checks]\ntest = 'old'\n")
        count = 0

        def answer(_prompt):
            nonlocal count
            count += 1
            if count == 1:
                return "new"
            if count == 22:
                target.write_text("[checks]\ntest = 'someone else'\n")
                return "y"
            return ""

        # Four checks, eight harnesses, skill prompt, eight phase selections, and confirmation.
        with patch("builtins.input", side_effect=answer):
            with self.assertRaises(SystemExit) as error:
                run_init(["--repo", str(self.repo)])
        self.assertEqual(error.exception.code, 2)
        self.assertEqual(target.read_text(), "[checks]\ntest = 'someone else'\n")

    def test_existing_crlf_file_is_unchanged_when_user_keeps_defaults(self):
        target = self.repo / "atb.toml"
        original = b"# comment\r\n[checks]\r\ntest = 'pytest'\r\n"
        target.write_bytes(original)
        answers = [""] * 21
        with patch("builtins.input", side_effect=answers), contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(run_init(["--repo", str(self.repo)]), 0)
        self.assertEqual(target.read_bytes(), original)


if __name__ == "__main__":
    unittest.main()
