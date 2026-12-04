import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from terminal_ui import terminal_text, wrap_terminal


CLI = Path(__file__).with_name("toolbelt.py").resolve()


class TerminalUITest(unittest.TestCase):
    def test_control_characters_and_wide_text(self):
        self.assertEqual(terminal_text("foo\x1b[2J\tbar"), "foo [2J bar")
        self.assertEqual(wrap_terminal("ready 漢字", 8), ["ready 漢", "字"])
        self.assertEqual(wrap_terminal("a\u0301b", 2), ["a\u0301b"])

    def test_noninteractive_terminal_gets_a_cli_fallback(self):
        with tempfile.TemporaryDirectory() as directory:
            state = Path(directory) / "state"
            result = subprocess.run([sys.executable, "-B", CLI, "tui"],
                                    env=dict(os.environ, TOOLBELT_HOME=str(state)),
                                    capture_output=True, text=True)
            self.assertEqual(result.returncode, 2)
            self.assertIn("Use atb runs or atb report", result.stderr)
            self.assertFalse(state.exists())

    @unittest.skipUnless(os.name == "posix", "requires a Unix pseudo-terminal")
    def test_browses_a_run_in_a_real_terminal_without_writing_state(self):
        import fcntl
        import pty
        import select
        import struct
        import termios
        import time

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory).resolve()
            repo = root / "repo"
            repo.mkdir()
            state = root / "state"
            env = dict(os.environ, TOOLBELT_HOME=str(state), TERM="xterm", ESCDELAY="25")
            for request in ("Older test request", "Newer test request"):
                subprocess.run([sys.executable, "-B", CLI, "start", request,
                                "--criterion", "Verify behavior", "--check", "true"],
                               cwd=repo, env=env, capture_output=True, check=True)
            database = state / "runs.db"
            before = database.read_bytes()

            master, slave = pty.openpty()
            try:
                fcntl.ioctl(slave, termios.TIOCSWINSZ, struct.pack("HHHH", 24, 100, 0, 0))
                with subprocess.Popen([sys.executable, "-B", CLI, "tui"], cwd=repo, env=env,
                                      stdin=slave, stdout=slave, stderr=slave) as process:
                    try:
                        def wait_for(fragment):
                            output = b""
                            deadline = time.monotonic() + 8
                            while fragment not in output and time.monotonic() < deadline:
                                readable, _, _ = select.select([master], [], [], 0.1)
                                if readable:
                                    output += os.read(master, 65536)
                                if process.poll() is not None:
                                    break
                            self.assertIn(fragment, output)
                            return output

                        wait_for(b"Enter Report")
                        os.write(master, b"j\r")
                        self.assertIn(b"Older test request", wait_for(b"## Acceptance criteria"))
                        os.write(master, b"\x1b")
                        wait_for(b"Enter Report")
                        os.write(master, b"q")
                        self.assertEqual(process.wait(timeout=5), 0)
                    finally:
                        if process.poll() is None:
                            process.kill()
            finally:
                os.close(slave)
                os.close(master)
            self.assertEqual(database.read_bytes(), before)
