"""Acceptance checks for project configuration initialization."""

import contextlib
import io
import math
import os
from pathlib import Path
import subprocess
import tempfile
import tomllib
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
        self.assertEqual(tomllib.loads(config)["checks"]["test"], "python -m unittest")
        out, _ = self.cli("--yes", "--check", "test=python -m unittest", "--check", "lint=ruff check .",
                          "--harness", "implement=pi", "--skill", "ux=skills/ux.md",
                          "--phase-skill", "implement=ux")
        self.assertIn("No changes", out)

    @unittest.skipUnless(os.name == "posix", "POSIX permits carriage returns in path components")
    def test_project_root_preserves_control_character_in_checkout_name(self):
        neighboring = self.repo / "client\r"
        neighboring.mkdir()
        subprocess.run(["git", "init", "-q"], cwd=neighboring, check=True)
        self.cli("--yes", "--check", "test=pytest", cwd=neighboring)
        self.assertTrue((neighboring / "atb.toml").exists())
        self.assertFalse((self.repo / "atb.toml").exists())

    def test_project_root_preserves_trailing_space_in_checkout_name(self):
        neighboring = self.repo / "client "
        neighboring.mkdir()
        subprocess.run(["git", "init", "-q"], cwd=neighboring, check=True)
        self.cli("--yes", "--check", "test=pytest", cwd=neighboring)
        self.assertTrue((neighboring / "atb.toml").exists())
        self.assertFalse((self.repo / "atb.toml").exists())

    def test_options_without_yes_fail_before_existing_config_prompt(self):
        path = self.repo / "atb.toml"
        path.write_text("[checks]\ntest = 'pytest'\n")
        output, error = self.cli("--check", "test=changed", code=2)
        self.assertEqual(output, "")
        self.assertIn("--yes is required", error)
        self.assertNotIn("Found existing", error)
        self.assertEqual(path.read_text(), "[checks]\ntest = 'pytest'\n")

    def test_updates_quoted_table_and_key(self):
        originals = [
            '["checks"]\ntest = "old"\n',
            '[checks]\n"test" = "old"\n',
        ]
        for original in originals:
            with self.subTest(original=original):
                path = self.repo / "atb.toml"
                path.write_text(original)
                self.cli("--yes", "--check", "test=changed")
                self.assertEqual(tomllib.loads(path.read_text())["checks"]["test"], "changed")
                path.unlink()

    def test_phase_skill_names_only_allow_exact_empty_value(self):
        source = self.repo / "atb.toml"
        source.write_text('[skills]\na = "a.md"\n[phase_skills]\nimplement = ["a"]\n')
        self.cli("--yes", "--phase-skill", "implement=,,", code=2)
        self.assertEqual(tomllib.loads(source.read_text())["phase_skills"]["implement"], ["a"])
        self.cli("--yes", "--phase-skill", "implement=")
        self.assertEqual(tomllib.loads(source.read_text())["phase_skills"]["implement"], [])

    def test_existing_config_is_preserved_when_update_is_declined(self):
        path = self.repo / "atb.toml"
        original = b"# keep\r\n[checks]\r\ntest = 'pytest'\r\n"
        path.write_bytes(original)
        output = io.StringIO()
        with patch("builtins.input", return_value="n") as prompt, contextlib.redirect_stdout(output):
            self.assertEqual(run_init(["--repo", str(self.repo)]), 0)
        prompt.assert_called_once()
        self.assertIn("Found existing", output.getvalue())
        self.assertIn("left unchanged", output.getvalue())
        self.assertEqual(path.read_bytes(), original)

    def test_existing_config_can_be_updated_after_confirmation(self):
        path = self.repo / "atb.toml"
        path.write_text("[checks]\ntest = 'pytest'\n")
        answers = iter(["y", "make test", "n", "n"])
        output = io.StringIO()
        with patch("builtins.input", side_effect=lambda _prompt: next(answers)), contextlib.redirect_stdout(output):
            self.assertEqual(run_init(["--repo", str(self.repo)]), 0)
        self.assertEqual(path.read_text(), "[checks]\ntest = 'pytest'\n")
        self.assertIn("Cancelled; no files changed.", output.getvalue())

    def test_new_project_gets_bundled_skill_catalog(self):
        self.cli("--yes")
        from skill_config import read_config
        config = read_config(self.repo / "atb.toml")
        self.assertEqual(config["phase_skills"], {
            "explore": ["pstack"], "plan": ["pstack"], "review": ["pstack"],
            "implement": ["caveman"], "verify": ["pstack"]})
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

    def test_nan_in_unrelated_toml_table_does_not_block_config_update(self):
        path = self.repo / "atb.toml"
        path.write_text("[custom]\nthreshold = nan\n\n[checks]\ntest = 'old'\n")
        self.cli("--yes", "--check", "test=changed")
        config = tomllib.loads(path.read_text())
        self.assertEqual(config["checks"]["test"], "changed")
        self.assertTrue(math.isnan(config["custom"]["threshold"]))

    def test_invalid_toml_is_left_untouched(self):
        target = self.repo / "atb.toml"
        target.write_text("[checks\ntest = nope\n")
        before = target.read_bytes()
        _, err = self.cli("--yes", "--check", "test=make test", code=2)
        self.assertIn("atb.toml", err)
        self.assertEqual(target.read_bytes(), before)

    def test_interactive_cancel_does_not_write(self):
        answers = ["pytest", "", "n"]
        output = io.StringIO()
        with patch("builtins.input", side_effect=answers), contextlib.redirect_stdout(output):
            self.assertEqual(run_init(["--repo", str(self.repo)]), 0)
        self.assertFalse((self.repo / "atb.toml").exists())
        self.assertIn("Cancelled", output.getvalue())

    def test_interactive_explains_remaining_configuration_prompts(self):
        answers = iter(["", "y"] + [""] * 21)
        output = io.StringIO()
        with patch("builtins.input", side_effect=lambda _prompt: next(answers)), contextlib.redirect_stdout(output):
            self.assertEqual(run_init(["--repo", str(self.repo)]), 0)
        self.assertIn("Next: lint, typecheck and build commands", output.getvalue())
        self.assertIn("then skills to add and phase assignments", output.getvalue())
        self.assertIn("Press Enter at any prompt to skip it", output.getvalue())

    def test_interactive_phase_assignment_from_the_catalog(self):
        def answer(prompt):
            if prompt.startswith(("Customize", "Write this")):
                return "y"
            if prompt.startswith("Skills for implement"):
                return "caveman,impeccable"
            return ""
        with patch("builtins.input", side_effect=answer), contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(run_init(["--repo", str(self.repo)]), 0)
        config = tomllib.loads((self.repo / "atb.toml").read_text())
        self.assertEqual(config["phase_skills"]["implement"], ["caveman", "impeccable"])

    def test_check_edit_preserves_table_and_literal_string_comments(self):
        path = self.repo / "atb.toml"
        path.write_text("[checks] # local checks\ntest = 'echo #old' # keep this\n")
        self.cli("--yes", "--check", "test=pytest")
        self.assertEqual(path.read_text(), '[checks] # local checks\ntest = "pytest" # keep this\n')

    def test_busy_config_is_preserved(self):
        lock = self.repo / "atb.toml.lock"
        lock.write_text("writer")
        self.cli("--yes", code=2)
        self.assertEqual(lock.read_text(), "writer")
        self.assertFalse((self.repo / "atb.toml").exists())

    def test_bad_skill_source_and_unknown_check_do_not_write(self):
        self.cli("--yes", "--skill", "unsafe=file.txt", code=2)
        self.assertFalse((self.repo / "atb.toml").exists())
        self.cli("--yes", "--check", "compile=make", code=2)
        self.assertFalse((self.repo / "atb.toml").exists())

    def test_disable_skill_removes_only_selected_phase_entry(self):
        target = self.repo / "atb.toml"
        target.write_text('[skills]\na = "a.md"\nb = "b.md"\n\n[phase_skills]\nimplement = ["a", "b"]\nreview = ["a"]\n')
        self.cli("--yes", "--disable-skill", "implement = a")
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
                return "y"
            if count == 2:
                return "new"
            if _prompt.startswith("Write this configuration"):
                target.write_text("[checks]\ntest = 'someone else'\n")
                return "y"
            return ""

        # Existing-file confirmation, test command, optional customization, and final diff.
        with patch("builtins.input", side_effect=answer):
            with self.assertRaises(SystemExit) as error:
                run_init(["--repo", str(self.repo)])
        self.assertEqual(error.exception.code, 2)
        self.assertEqual(target.read_text(), "[checks]\ntest = 'someone else'\n")

    def test_existing_crlf_file_is_unchanged_when_user_keeps_defaults(self):
        target = self.repo / "atb.toml"
        original = b"# comment\r\n[checks]\r\ntest = 'pytest'\r\n"
        target.write_bytes(original)
        answers = ["", ""]
        with patch("builtins.input", side_effect=answers), contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(run_init(["--repo", str(self.repo)]), 0)
        self.assertEqual(target.read_bytes(), original)


if __name__ == "__main__":
    unittest.main()
