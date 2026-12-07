"""Packaging and contract checks for the bundled web client."""

from pathlib import Path
import re
import unittest

ROOT = Path(__file__).resolve().parent
WEB = ROOT / "agent_toolbelt" / "resources" / "web"


class WebClientTest(unittest.TestCase):
    def test_resources_are_local_and_discoverable(self):
        for name in ("index.html", "app.js", "app.css", "i18n.js"):
            self.assertTrue((WEB / name).is_file(), name)
        from run_server import resolve_web_root
        discovered = resolve_web_root() / "index.html"
        self.assertTrue(discovered.is_file())
        self.assertEqual(discovered.resolve(), (WEB / "index.html").resolve())
        html = (WEB / "index.html").read_text(encoding="utf-8")
        js = (WEB / "app.js").read_text(encoding="utf-8")
        css = (WEB / "app.css").read_text(encoding="utf-8")
        for blob in (html, js, css):
            self.assertIsNone(re.search(r"https?://(?!127\.0\.0\.1)", blob))
            self.assertNotIn("cdn.", blob)
            self.assertNotIn("unpkg.", blob)
            self.assertNotIn("jsdelivr.", blob)

    def test_web_modules_stay_on_stdlib_surface(self):
        # Browser modules must not imply a Node build step.
        for name in ("app.js", "i18n.js"):
            text = (WEB / name).read_text(encoding="utf-8")
            self.assertNotIn("require(", text)
            self.assertNotIn("process.env", text)
            self.assertNotIn("node:", text)

    def test_setup_lists_web_assets(self):
        setup_text = (ROOT / "setup.py").read_text(encoding="utf-8")
        self.assertIn('resources" / "web"', setup_text)
        self.assertIn("WEB_FILES", setup_text)
        names = {path.name for path in WEB.iterdir() if path.is_file()}
        self.assertTrue({"index.html", "app.js", "app.css", "i18n.js"} <= names)


if __name__ == "__main__":
    unittest.main()
