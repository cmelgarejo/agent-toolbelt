"""Tests for the release_publish helper."""

import importlib.util
import tempfile
import unittest
from pathlib import Path


def load_release_publish():
    path = Path(__file__).with_name("scripts") / "release_publish.py"
    spec = importlib.util.spec_from_file_location("release_publish", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class ReleasePublishTest(unittest.TestCase):
    def test_changelog_section_detection(self):
        release = load_release_publish()
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "CHANGELOG.md").write_text("# Changelog\n\n## 1.2.3\n\nNotes.\n")
            release.ROOT = root
            self.assertTrue(release.changelog_has_version("1.2.3"))
            self.assertFalse(release.changelog_has_version("1.2.4"))

    def test_set_pyproject_version(self):
        release = load_release_publish()
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "pyproject.toml").write_text('[project]\nversion = "0.0.0"\n')
            release.ROOT = root
            release.set_pyproject_version("9.8.7", dry_run=False)
            text = (root / "pyproject.toml").read_text()
            self.assertIn('version = "9.8.7"', text)

    def test_require_run_id_rejects_empty(self):
        release = load_release_publish()
        with self.assertRaises(SystemExit):
            release.require_run_id("", "publish.yml")
        with self.assertRaises(SystemExit):
            release.require_run_id("null", "publish.yml")

    def test_require_run_id_accepts_numeric(self):
        release = load_release_publish()
        self.assertEqual(release.require_run_id("48133032764", "publish.yml"), "48133032764")


if __name__ == "__main__":
    unittest.main()