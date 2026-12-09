"""Tests for release_version helpers."""

import importlib.util
import unittest
from pathlib import Path


def load():
    path = Path(__file__).with_name("scripts") / "release_version.py"
    spec = importlib.util.spec_from_file_location("release_version", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class ReleaseVersionTest(unittest.TestCase):
    def test_bump_patch(self):
        rv = load()
        self.assertEqual(rv.bump("0.1.1", "patch"), "0.1.2")
        self.assertEqual(rv.bump("0.1.9", "minor"), "0.2.0")
        self.assertEqual(rv.bump("0.9.9", "major"), "1.0.0")

    def test_resolve_target(self):
        rv = load()
        self.assertEqual(rv.resolve_target("patch", "1.2.3"), "1.2.4")
        self.assertEqual(rv.resolve_target("0.3.0", "1.2.3"), "0.3.0")


if __name__ == "__main__":
    unittest.main()