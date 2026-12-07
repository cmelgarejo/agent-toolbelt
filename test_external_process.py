"""External process environment handling for frozen builds."""

import os
import subprocess
import sys
import unittest
from unittest.mock import patch

import external_process


class ExternalEnvironmentTest(unittest.TestCase):
    def test_restores_host_loader_variables(self):
        values = {
            "LD_LIBRARY_PATH": "/bundle/lib",
            "LD_LIBRARY_PATH_ORIG": "/host/lib",
            "ATB_VALUE": "kept",
        }
        with patch.object(external_process.sys, "frozen", True, create=True), \
                patch.object(external_process.sys, "platform", "linux"):
            clean = external_process._external_environment(values)
        self.assertEqual(clean["LD_LIBRARY_PATH"], "/host/lib")
        self.assertNotIn("LD_LIBRARY_PATH_ORIG", clean)
        self.assertEqual(clean["ATB_VALUE"], "kept")
        self.assertEqual(values["LD_LIBRARY_PATH"], "/bundle/lib")

    def test_removes_bundle_loader_variables_without_host_values(self):
        values = {"LD_LIBRARY_PATH": "/bundle/lib"}
        with patch.object(external_process.sys, "frozen", True, create=True), \
                patch.object(external_process.sys, "platform", "linux"):
            clean = external_process._external_environment(values)
        self.assertNotIn("LD_LIBRARY_PATH", clean)

    def test_restores_macos_library_and_framework_paths(self):
        values = {
            "DYLD_LIBRARY_PATH": "/bundle/dylib",
            "DYLD_LIBRARY_PATH_ORIG": "/host/dylib",
            "DYLD_FRAMEWORK_PATH": "/bundle/frameworks",
            "DYLD_FRAMEWORK_PATH_ORIG": "/host/frameworks",
        }
        with patch.object(external_process.sys, "frozen", True, create=True), \
                patch.object(external_process.sys, "platform", "darwin"):
            clean = external_process._external_environment(values)
        self.assertEqual(clean["DYLD_LIBRARY_PATH"], "/host/dylib")
        self.assertEqual(clean["DYLD_FRAMEWORK_PATH"], "/host/frameworks")
        self.assertNotIn("DYLD_LIBRARY_PATH_ORIG", clean)
        self.assertNotIn("DYLD_FRAMEWORK_PATH_ORIG", clean)

    def test_removes_macos_bundle_paths_without_host_values(self):
        values = {"DYLD_LIBRARY_PATH": "/tmp/_MEI123/dylib",
                  "DYLD_FRAMEWORK_PATH": "/tmp/_MEI123/frameworks"}
        with patch.object(external_process.sys, "frozen", True, create=True), \
                patch.object(external_process.sys, "platform", "darwin"), \
                patch.object(external_process.sys, "_MEIPASS", "/tmp/_MEI123", create=True):
            clean = external_process._external_environment(values)
        self.assertNotIn("DYLD_LIBRARY_PATH", clean)
        self.assertNotIn("DYLD_FRAMEWORK_PATH", clean)

    def test_macos_preserves_host_paths_without_original_markers(self):
        values = {
            "DYLD_LIBRARY_PATH": "/opt/vendor/lib:/custom/lib",
            "DYLD_FRAMEWORK_PATH": "/opt/vendor/Frameworks",
        }
        with patch.object(external_process.sys, "frozen", True, create=True), \
                patch.object(external_process.sys, "platform", "darwin"), \
                patch.object(external_process.sys, "_MEIPASS", "/tmp/_MEI123", create=True):
            clean = external_process._external_environment(values)
        self.assertEqual(clean["DYLD_LIBRARY_PATH"], values["DYLD_LIBRARY_PATH"])
        self.assertEqual(clean["DYLD_FRAMEWORK_PATH"], values["DYLD_FRAMEWORK_PATH"])

    def test_macos_removes_only_bundle_entries_and_keeps_order(self):
        values = {
            "DYLD_LIBRARY_PATH": "/host/first:/tmp/_MEI123/lib:/host/second",
            "DYLD_FRAMEWORK_PATH": "/tmp/_MEI123/Frameworks:/host/Frameworks",
        }
        with patch.object(external_process.sys, "frozen", True, create=True), \
                patch.object(external_process.sys, "platform", "darwin"), \
                patch.object(external_process.sys, "_MEIPASS", "/tmp/_MEI123", create=True):
            clean = external_process._external_environment(values)
        self.assertEqual(clean["DYLD_LIBRARY_PATH"], "/host/first:/host/second")
        self.assertEqual(clean["DYLD_FRAMEWORK_PATH"], "/host/Frameworks")

    def test_unfrozen_environment_is_unchanged(self):
        values = {"LD_LIBRARY_PATH": "/custom/lib"}
        with patch.object(external_process.sys, "frozen", False, create=True):
            self.assertIs(external_process._external_environment(values), values)

    def test_child_receives_cleaned_environment(self):
        values = dict(os.environ, LD_LIBRARY_PATH="/bundle/lib",
                      LD_LIBRARY_PATH_ORIG="/host/lib", ATB_CHILD_MARKER="present")
        with patch.object(external_process.sys, "frozen", True, create=True), \
                patch.object(external_process.sys, "platform", "linux"):
            result = external_process.run_external(
                [sys.executable, "-c", "import os; print(os.environ['LD_LIBRARY_PATH']); print(os.environ['ATB_CHILD_MARKER'])"],
                env=values, capture_output=True, text=True, check=True,
            )
        self.assertEqual(result.stdout.splitlines(), ["/host/lib", "present"])

    def test_windows_library_path_is_restored_after_spawn(self):
        setter_calls = []
        with patch.object(external_process.sys, "frozen", True, create=True), \
                patch.object(external_process.sys, "platform", "win32"), \
                patch.object(external_process, "_get_windows_dll_directory", return_value="bundle-dir"), \
                patch.object(external_process, "_set_windows_dll_directory", side_effect=setter_calls.append):
            with external_process._windows_external_spawn():
                self.assertEqual(setter_calls, [None])
            self.assertEqual(setter_calls, [None, "bundle-dir"])


if __name__ == "__main__":
    unittest.main()
