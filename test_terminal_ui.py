import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from terminal_ui import browse, terminal_text, wrap_terminal


CLI = Path(__file__).with_name("toolbelt.py").resolve()


class TerminalUITest(unittest.TestCase):
    def test_control_characters_and_wide_text(self):
        self.assertEqual(terminal_text("foo\x1b[2J\tbar"), "foo [2J bar")
        self.assertEqual(wrap_terminal("ready 漢字", 8), ["ready 漢", "字"])
        self.assertEqual(wrap_terminal("a\u0301b", 2), ["a\u0301b"])

    def test_detail_uses_incremental_activity_and_report_navigation(self):
        class Curses:
            error = RuntimeError
            A_BOLD, A_DIM, A_REVERSE = 1, 2, 4
            KEY_UP, KEY_DOWN, KEY_PPAGE, KEY_NPAGE, KEY_ENTER = 259, 258, 339, 338, 343

            @staticmethod
            def curs_set(_):
                pass

        class Screen:
            keys = [10, ord("r"), ord("f"), 338, ord("p"), 27, 27, ord("q")]

            def __init__(self):
                self.lines = []

            def keypad(self, _):
                pass

            def getmaxyx(self):
                return (9, 100)

            def erase(self):
                pass

            def addstr(self, y, x, line, style=0):
                self.lines.append(line)

            def refresh(self):
                pass

            def getch(self):
                return self.keys.pop(0)

        screen = Screen()
        run = {"id": "run-a", "phase": "implement", "workflow": "sdlc", "request": "Fix it"}
        seen_cursors = []
        all_events = [{"id": i, "type": "attempt_started" if i == 1 else "checked",
                       "timestamp": f"t{i}", "invocation": "exec", "attempt": "run-a/1/implement",
                       "phase": "implement", "role": "Developer", "harness": "pi",
                       "work_id": "run-a/implement", "parent_id": None} for i in range(1, 7)]
        events = all_events[:1]

        def load_events(task, cursor):
            self.assertEqual(task, "run-a")
            seen_cursors.append(cursor)
            if cursor:
                events.extend(all_events[1:])
            return [item for item in events if item["id"] > cursor]

        reports = []
        browse(Curses, screen, lambda: [run], lambda task: reports.append(task) or "# Report", "repo", load_events)
        self.assertEqual(seen_cursors, [0, 1])
        self.assertEqual(reports, ["run-a"])
        output = "\n".join(screen.lines)
        self.assertIn("Developer", output)
        self.assertIn("liveness unknown", output)
        self.assertIn("Recent activity", output)
        self.assertIn("#6", output)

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
        import errno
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

            master_fd, slave_fd = pty.openpty()
            with os.fdopen(master_fd, "r+b", buffering=0) as master, \
                    os.fdopen(slave_fd, "rb", buffering=0) as slave:
                fcntl.ioctl(slave, termios.TIOCSWINSZ, struct.pack("HHHH", 24, 100, 0, 0))
                with subprocess.Popen([sys.executable, "-B", CLI, "tui"], cwd=repo, env=env,
                                      stdin=slave, stdout=slave, stderr=slave) as process:
                    slave.close()
                    try:
                        def read_terminal():
                            readable, _, _ = select.select([master], [], [], 0.1)
                            if not readable:
                                return b""
                            try:
                                return master.read(65536) or None
                            except OSError as error:
                                if error.errno != errno.EIO:
                                    raise
                                # Linux reports EIO when the last slave closes.
                                return None

                        def wait_for(fragment):
                            output = bytearray()
                            deadline = time.monotonic() + 8
                            while fragment not in output and time.monotonic() < deadline:
                                chunk = read_terminal()
                                if chunk is None:
                                    break
                                output.extend(chunk)
                            self.assertIn(fragment, output)
                            return output

                        wait_for(b"Enter Report")
                        master.write(b"j\r")
                        wait_for(b"Recent activity")
                        master.write(b"p")
                        self.assertIn(b"Older test request", wait_for(b"## Acceptance criteria"))
                        master.write(b"\x1b")
                        wait_for(b"Recent activity")
                        master.write(b"\x1b")
                        wait_for(b"Enter Report")
                        master.write(b"q")

                        # Curses can wait for pending terminal output while
                        # restoring terminal modes. Drain it until exit.
                        deadline = time.monotonic() + 5
                        output = bytearray()
                        while process.poll() is None and time.monotonic() < deadline:
                            chunk = read_terminal()
                            if chunk is None:
                                time.sleep(0.01)
                            else:
                                output.extend(chunk)
                        self.assertEqual(process.poll(), 0, f"TUI output after quit: {output!r}")
                    finally:
                        if process.poll() is None:
                            process.kill()
            self.assertEqual(database.read_bytes(), before)
