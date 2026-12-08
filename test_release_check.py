"""Gates for the PyPI and TestPyPI release identity checks."""

from pathlib import Path
import importlib.util
import tomllib
import unittest


def load_gate():
    path = Path(__file__).with_name("scripts") / "check_release_version.py"
    spec = importlib.util.spec_from_file_location("check_release_version", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


gate = load_gate()


class ReleaseCheckTest(unittest.TestCase):
    def test_production_tag_matches_a_final_version(self):
        self.assertEqual(gate.expected_version("push", "v0.1.0", ""), "0.1.0")
        self.assertEqual(gate.expected_version("push", "v1.2.3", ""), "1.2.3")

    def test_prerelease_and_partial_tags_are_rejected(self):
        for ref in ("v0.1.0rc1", "v0.1", "v1", "0.1.0", "v01.2.3", "v1.2.3.post1"):
            with self.assertRaises(ValueError):
                gate.expected_version("push", ref, "")

    def test_dispatch_requires_a_unique_release_candidate(self):
        self.assertEqual(gate.expected_version("workflow_dispatch", "main", "0.1.0rc1"), "0.1.0rc1")
        for version in ("0.1.0", "0.1.0a1", "0.1.0rc", "v0.1.0rc1", ""):
            with self.assertRaises(ValueError):
                gate.expected_version("workflow_dispatch", "main", version)

    def test_pull_requests_cannot_select_a_version(self):
        with self.assertRaises(ValueError):
            gate.expected_version("pull_request", "v0.1.0", "0.1.0rc1")

    def test_revision_must_be_a_full_lowercase_sha(self):
        sha = "0123456789abcdef0123456789abcdef01234567"
        self.assertEqual(gate.require_sha(sha), sha)
        with self.assertRaises(ValueError):
            gate.require_sha(sha.upper())
        with self.assertRaises(ValueError):
            gate.require_sha(sha[:-1])

    def test_version_is_read_from_pyproject_and_not_hardcoded(self):
        root = Path(__file__).parent
        version = gate.project_version(root)
        recorded = tomllib.loads((root / "pyproject.toml").read_text())["project"]["version"]
        self.assertEqual(version, recorded)
        source = (root / "toolbelt.py").read_text()
        self.assertNotIn(f'"{version}"', source)
        self.assertNotIn(f"'{version}'", source)
        self.assertIn("importlib.metadata", source)

    def test_license_gate_matches_the_checkout(self):
        root = Path(__file__).parent
        present = any((root / name).is_file() for name in gate.LICENSE_NAMES)
        self.assertEqual(gate.license_present(root), present)


if __name__ == "__main__":
    unittest.main()
