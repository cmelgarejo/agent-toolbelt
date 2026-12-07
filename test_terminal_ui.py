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
            KEY_UP, KEY_DOWN, KEY_PPAGE, KEY_NPAGE, KEY_ENTER, KEY_LEFT, KEY_RIGHT = 259, 258, 339, 338, 343, 260, 261

            @staticmethod
            def curs_set(_):
                pass

        class Screen:
            keys = [10, ord("r"), 10, 338, 339, 261, 260, 27, 338, 27, 27, 10,
                    ord("p"), 338, 339, 27, ord("q")]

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
        all_events = [
            {"id": 1, "type": "attempt_started", "timestamp": "t1", "invocation": "exec-a",
             "attempt": "run-a/1/implement", "phase": "implement", "role": "Developer", "harness": "pi",
             "work_id": "run-a/implement", "parent_id": None},
            {"id": 2, "type": "attempt_finished", "timestamp": "t2", "invocation": "exec-a",
             "attempt": "run-a/1/implement", "phase": "implement", "role": "Developer", "harness": "pi",
             "work_id": "run-a/implement", "parent_id": None, "outcome": "accepted",
             "duration_ms": 42, "tokens": 99, "turns": 1},
            {"id": 3, "type": "attempt_started", "timestamp": "t3", "invocation": "exec-b",
             "attempt": "run-a/1/implement", "phase": "implement", "role": "Developer", "harness": "codex",
             "work_id": "run-a/implement", "parent_id": None},
        ]
        events = all_events[:1]

        def load_events(task, cursor):
            self.assertEqual(task, "run-a")
            seen_cursors.append(cursor)
            if cursor:
                events.extend(event for event in all_events if event["id"] > cursor)
            return [item for item in events if item["id"] > cursor]

        reports = []
        report_body = "# Report\n" + "\n".join(f"report line {i}" for i in range(1, 13))
        browse(Curses, screen, lambda *a, **k: [run], lambda task: reports.append(task) or report_body, "repo", load_events)
        self.assertEqual(seen_cursors, [0, 1])
        self.assertEqual(reports, ["run-a"])
        output = "\n".join(screen.lines)
        self.assertIn("Developer", output)
        self.assertIn("liveness unknown", output)
        self.assertIn("Recent activity", output)
        self.assertIn("execution_id: exec-a", output)
        self.assertIn("execution_id: exec-b", output)
        self.assertIn("attempt_id: run-a/1/implement", output)
        self.assertIn("started event: 1 · t1", output)
        self.assertIn("finished event: 2 · t2", output)
        self.assertIn("reported metrics: {'duration_ms': 42, 'tokens': 99, 'turns': 1}", output)
        self.assertIn("#3 t3 attempt_started implement", output)
        self.assertIn("report line 5", output)

    def test_small_terminal_draws_safe_prompt_and_filtered_empty_selection_is_inert(self):
        class Curses:
            error = RuntimeError
            A_BOLD, A_DIM, A_REVERSE = 1, 2, 4
            KEY_UP, KEY_DOWN, KEY_PPAGE, KEY_NPAGE, KEY_ENTER, KEY_LEFT, KEY_RIGHT = 259, 258, 339, 338, 343, 260, 261

            @staticmethod
            def curs_set(_):
                pass

        class Screen:
            def __init__(self, size, keys):
                self.size, self.keys, self.lines = size, list(keys), []

            def keypad(self, _): pass
            def getmaxyx(self): return self.size
            def erase(self): pass
            def addstr(self, y, x, line, style=0): self.lines.append(line)
            def refresh(self): pass
            def getch(self): return self.keys.pop(0)

        tiny = Screen((3, 12), [10, 261, ord("q")])
        browse(Curses, tiny, lambda *a, **k: [], lambda _: "", "repo")
        self.assertTrue(tiny.lines)

        first = {"id": "run-a", "phase": "implement", "workflow": "sdlc", "request": "one"}
        second = {"id": "run-b", "phase": "implement", "workflow": "sdlc", "request": "two"}
        rows = [first]
        load_count = 0

        def load_runs(view="visible", query=""):
            nonlocal load_count
            load_count += 1
            if load_count > 1:
                rows[:] = [second]
            return list(rows)

        def load_events(run_id, cursor):
            if run_id == "run-a":
                return [{"id": 1, "type": "attempt_started", "timestamp": "t", "phase": "implement",
                         "invocation": "e", "role": "Developer", "harness": "pi"}]
            return []

        reports = []
        screen = Screen((24, 80), [ord("f"), ord("r"), 10, ord("p"), ord("q")])

        browse(Curses, screen, load_runs, lambda task: reports.append(task) or "report", "repo", load_events)
        self.assertEqual(reports, [])

    def test_refresh_polls_only_selected_run_unless_role_filter_needs_recalculation(self):
        class Curses:
            error = RuntimeError
            A_BOLD, A_DIM, A_REVERSE = 1, 2, 4
            KEY_UP, KEY_DOWN, KEY_PPAGE, KEY_NPAGE, KEY_ENTER, KEY_LEFT, KEY_RIGHT = 259, 258, 339, 338, 343, 260, 261

            @staticmethod
            def curs_set(_): pass

        class Screen:
            def __init__(self, keys): self.keys, self.lines = list(keys), []
            def keypad(self, _): pass
            def getmaxyx(self): return (24, 100)
            def erase(self): pass
            def addstr(self, y, x, line, style=0): self.lines.append(line)
            def refresh(self): pass
            def getch(self): return self.keys.pop(0)

        runs = [{"id": name, "phase": "implement", "workflow": "sdlc", "request": name}
                for name in ("A", "B")]
        observed = {
            "A": [{"id": 10, "type": "attempt_started", "timestamp": "t", "invocation": "a",
                   "phase": "implement", "role": "Developer", "harness": "pi"}],
            "B": [{"id": 20, "type": "attempt_started", "timestamp": "t", "invocation": "b",
                   "phase": "implement", "role": "Developer", "harness": "codex"}],
        }
        calls = []

        def load_events(run_id, cursor):
            calls.append((run_id, cursor))
            return [event for event in observed[run_id] if event["id"] > cursor]

        # Opening and refreshing A must not load B when the role filter is off.
        browse(Curses, Screen([10, ord("r"), ord("q")]), lambda *a, **k: runs,
               lambda _: "", "all", load_events)
        self.assertEqual(calls, [("A", 0), ("A", 10)])

        calls.clear()
        # Filtering forces initial discovery, then refresh polls both cached cursors.
        browse(Curses, Screen([ord("f"), ord("r"), ord("q")]), lambda *a, **k: runs,
               lambda _: "", "all", load_events)
        self.assertEqual(calls, [("A", 0), ("B", 0), ("A", 10), ("B", 20)])

    def test_enter_is_ignored_in_report_and_disappearing_run_clears_execution_mode(self):
        class Curses:
            error = RuntimeError
            A_BOLD, A_DIM, A_REVERSE = 1, 2, 4
            KEY_UP, KEY_DOWN, KEY_PPAGE, KEY_NPAGE, KEY_ENTER, KEY_LEFT, KEY_RIGHT = 259, 258, 339, 338, 343, 260, 261

            @staticmethod
            def curs_set(_): pass

        class Screen:
            def __init__(self, keys): self.keys, self.frame, self.frames = list(keys), [], []
            def keypad(self, _): pass
            def getmaxyx(self): return (24, 100)
            def erase(self): self.frame = []
            def addstr(self, y, x, line, style=0): self.frame.append(line)
            def refresh(self): self.frames.append(list(self.frame))
            def getch(self): return self.keys.pop(0)

        run = {"id": "A", "phase": "implement", "workflow": "sdlc", "request": "A"}
        event = {"id": 10, "type": "attempt_started", "timestamp": "t", "invocation": "exec",
                 "phase": "implement", "role": "Developer", "harness": "pi"}
        reports = []
        report_screen = Screen([10, ord("p"), 10, 27, ord("q")])
        browse(Curses, report_screen, lambda *a, **k: [run], lambda task: reports.append(task) or "# report", "repo",
               lambda _run, cursor: [event] if cursor < 10 else [])
        self.assertEqual(reports, ["A"])
        self.assertIn("Toolbelt / Run activity", report_screen.frames[-1][0])
        self.assertNotIn("Toolbelt / Execution", report_screen.frames[-1][0])

        replacement = {"id": "B", "phase": "implement", "workflow": "sdlc", "request": "B"}
        loads = 0

        def load_runs(view="visible", query=""):
            nonlocal loads
            loads += 1
            return [run] if loads == 1 else [replacement]

        lost_screen = Screen([10, 10, ord("r"), 10, ord("q")])
        browse(Curses, lost_screen, load_runs, lambda _: "", "repo",
               lambda run_id, cursor: [dict(event, invocation=run_id)] if cursor < 10 else [])
        self.assertIn("Toolbelt / Run activity", lost_screen.frames[-1][0])
        self.assertIn("B", "\n".join(lost_screen.frames[-1]))
        self.assertNotIn("Toolbelt / Execution", lost_screen.frames[-1][0])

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

                        wait_for(b"Enter Details")
                        master.write(b"j\r")
                        wait_for(b"Recent activity")
                        master.write(b"p")
                        self.assertIn(b"Older test request", wait_for(b"Acceptance criteria"))
                        master.write(b"\x1b")
                        wait_for(b"Recent activity")
                        master.write(b"\x1b")
                        wait_for(b"Enter Details")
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


class PresentationTest(unittest.TestCase):
    def test_preferences_and_cli_overrides(self):
        from tui_presentation import preferences
        with tempfile.TemporaryDirectory() as directory:
            repo = Path(directory)
            (repo / 'atb.toml').write_text('[tui]\ntheme="ember"\nrefresh_interval=0.25\n')
            (repo / 'nested').mkdir()
            self.assertEqual(preferences(repo / 'nested'), {'theme': 'ember', 'refresh_interval': .25, 'language': 'en'})
            self.assertEqual(preferences(repo, 2, 'light'), {'theme': 'light', 'refresh_interval': 2., 'language': 'en'})
            for invalid in (0, -1, float('nan'), 100, True):
                with self.assertRaises(ValueError):
                    preferences(repo, invalid)

    def test_markdown_tables_code_and_control_characters(self):
        from tui_presentation import markdown_lines
        text = '# Heading\n\n| Phase | Status |\n|---|---|\n| plan | pass |\n\n```python\nprint("hi")\n```\n\n**bold** \x1b[2J'
        lines = markdown_lines(text, 60)
        plain = '\n'.join(''.join(t for t, _ in line) for line in lines)
        self.assertIn('Heading', plain)
        self.assertNotIn('# Heading', plain)
        self.assertIn('plan', plain)
        self.assertIn('print', plain)
        self.assertNotIn('\x1b', plain)
        self.assertTrue(any(style and style.bold for line in lines for _, style in line))

    def test_poll_updates_without_keys_and_preserves_selection(self):
        from unittest.mock import patch
        class Curses:
            error = RuntimeError
            A_BOLD, A_DIM, A_REVERSE = 1, 2, 4
            KEY_UP, KEY_DOWN, KEY_PPAGE, KEY_NPAGE, KEY_ENTER, KEY_LEFT, KEY_RIGHT = 259, 258, 339, 338, 343, 260, 261
            @staticmethod
            def curs_set(_): pass
        class Screen:
            def __init__(self): self.keys, self.frames, self.frame = [-1, -1, ord('q')], [], []
            def keypad(self, _): pass
            def timeout(self, interval): self.interval = interval
            def getmaxyx(self): return (40, 140)
            def erase(self): self.frame = []
            def addstr(self, y, x, text, style=0): self.frame.append(text)
            def refresh(self): self.frames.append('\n'.join(self.frame))
            def getch(self): return self.keys.pop(0)
        row = {'id': 'A', 'request': 'Email validation', 'phase': 'implement', 'workflow': 'sdlc'}
        calls = []
        def events(run_id, cursor):
            calls.append(cursor)
            event = {'id': 1 if cursor == 0 else 2, 'type': 'attempt_started' if cursor == 0 else 'attempt_finished',
                     'phase': 'implement', 'invocation': 'exec', 'timestamp': 'now', 'harness': 'codex',
                     'outcome': 'accepted', 'duration_ms': 1250, 'tokens': {'input': 200, 'output': 100}}
            return [event] if cursor < 2 else []
        screen = Screen()
        with patch('terminal_ui.time.monotonic', side_effect=[0, 0, 1, 1, 2, 2]):
            browse(Curses, screen, lambda *a, **k: [row], lambda _: '', 'demo', events)
        self.assertIn('Work queue', screen.frames[0])
        self.assertIn('running', screen.frames[0])
        self.assertIn('accepted', screen.frames[1])
        self.assertIn('300', screen.frames[1])
        self.assertEqual(calls, [0, 1, 2])
