import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from tui_i18n import LANGUAGES, MESSAGES, local_number, resolve_language, tr
from tui_presentation import activity_focus, dashboard_panels, preferences, PHASE_COLORS, THEMES
from terminal_ui import browse


class ExtensionTest(unittest.TestCase):
    def test_language_fallback_config_and_numbers(self):
        with patch.dict(os.environ, {'LC_ALL': 'pt_BR.UTF-8'}):
            self.assertEqual(resolve_language(), 'pt-BR')
        with patch.dict(os.environ, {'LC_ALL': 'es_AR.UTF-8'}):
            self.assertEqual(resolve_language(), 'es')
        with patch.dict(os.environ, {'LC_ALL': 'ja_JP.UTF-8'}):
            self.assertEqual(resolve_language(), 'en')
        with tempfile.TemporaryDirectory() as d:
            (Path(d) / 'atb.toml').write_text('[tui]\nlanguage="es"\ntheme="aurora"\n')
            self.assertEqual(preferences(d)['language'], 'es')
            self.assertEqual(preferences(d, language='pt-BR')['language'], 'pt-BR')
        self.assertEqual(local_number(12345, 'pt-BR'), '12.345')
        for language in LANGUAGES:
            for message, translations in MESSAGES.items():
                self.assertEqual(len(translations), 2)
                # All placeholders must have the same names across translations.
                import string
                fields = lambda s: {key for _, key, _, _ in string.Formatter().parse(s) if key}
                self.assertEqual(fields(message), fields(translations[0]))
                self.assertEqual(fields(message), fields(translations[1]))
        with self.assertRaises(ValueError): resolve_language('fr')

    def test_focus_animates_only_unfinished_current_phase(self):
        from agent_events import project_agents
        row = {'id': 'a', 'phase': 'implement', 'workflow': 'sdlc', 'request': 'plan unaltered user text'}
        event = {'id': 1, 'phase': 'implement', 'type': 'attempt_started', 'invocation': 'x', 'timestamp': '2026-12-07 10:00:00', 'harness': 'codex'}
        running = project_agents([event], 'a')['executions']
        first = activity_focus(row, running, 'es', 0)
        second = activity_focus(row, running, 'es', .25)
        self.assertNotEqual(first[0], second[0])
        self.assertIn('desarrollo', first)
        self.assertIn('codex', first)
        finished = project_agents([event, dict(event, id=2, type='attempt_finished', outcome='accepted')], 'a')['executions']
        self.assertIsNone(activity_focus(row, finished))
        self.assertIsNone(activity_focus(dict(row, phase='completed'), running))
        panels = dashboard_panels([row], row, running, [event], language='pt-BR', tick=0)
        self.assertEqual(panels[0][0], 'Fila de tarefas')
        self.assertIn(row['request'], '\n'.join(text for text, _ in panels[0][1]))
        self.assertEqual(len(PHASE_COLORS), 3)
        self.assertTrue(all(len(set(colors)) == 6 for colors in PHASE_COLORS.values()))
        self.assertTrue(set(PHASE_COLORS) <= set(THEMES))

    def test_modal_cancel_launch_and_background_refresh(self):
        class Curses:
            error = RuntimeError
            A_BOLD, A_DIM, A_REVERSE = 1, 2, 4
            KEY_UP, KEY_DOWN, KEY_PPAGE, KEY_NPAGE, KEY_ENTER, KEY_LEFT, KEY_RIGHT = 259, 258, 339, 338, 343, 260, 261
            @staticmethod
            def curs_set(_): pass
        class Screen:
            def __init__(self, keys): self.keys, self.lines = list(keys), []
            def keypad(self, _): pass
            def timeout(self, _): pass
            def getmaxyx(self): return (40, 140)
            def erase(self): pass
            def addstr(self, y, x, line, style=0): self.lines.append(line)
            def refresh(self): pass
            def getch(self): return self.keys.pop(0)
        class Process:
            def poll(self): return None
        launches = []
        def launch(*args):
            launches.append(args)
            return Process(), Path('/tmp/nonexistent-atb-test.log')
        screen = Screen([ord('n'), ord('a'), 27, ord('n'), *map(ord, 'Add email tests'), 9, 9, 9, 9, 10, ord('q')])
        browse(Curses, screen, lambda *a, **k: [], lambda _: '', 'repo', launch_task=launch, launch_repo='/repo', language='es')
        self.assertEqual(launches, [('/repo', 'Add email tests', 'sdlc', '', '')])
        self.assertIn('Nueva tarea', '\n'.join(screen.lines))

    @unittest.skipUnless(os.name == 'posix', 'fixture executable requires POSIX')
    def test_real_background_cli_launch_saves_run_and_error_log(self):
        import subprocess
        from tui_tasks import launch_task
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            repo = root / 'repo'; repo.mkdir()
            state = root / 'state'
            subprocess.run(['git', 'init', '-q', '-b', 'main', str(repo)], check=True)
            (repo / 'atb.toml').write_text('[skills]\n[phase_skills]\n[checks]\ntest="true"\n')
            (repo / 'app.py').write_text('print("baseline")\n')
            subprocess.run(['git', '-C', str(repo), 'add', '.'], check=True)
            subprocess.run(['git', '-C', str(repo), '-c', 'user.name=Test', '-c', 'user.email=test@example.invalid', 'commit', '-qm', 'baseline'], check=True)
            before = (repo / 'app.py').read_bytes()
            binary = root / 'bin'; binary.mkdir()
            codex = binary / 'codex'; codex.write_text('#!/bin/sh\necho fixture-launch-failure >&2\nexit 23\n'); codex.chmod(0o755)
            with patch.dict(os.environ, PATH=str(binary) + os.pathsep + os.environ['PATH']):
                process, log = launch_task(state, str(repo), 'Please fix app; $(touch NEVER)', check='true')
                self.assertNotEqual(process.wait(timeout=20), 0)
            text = log.read_text()
            self.assertIn('Run ', text)
            self.assertIn('fixture-launch-failure', text)
            self.assertTrue((state / 'runs.db').is_file())
            self.assertEqual((repo / 'app.py').read_bytes(), before)
            self.assertFalse((repo / 'NEVER').exists())
            self.assertNotIn('--human-review', text)
            with patch.dict(os.environ, PATH=str(binary) + os.pathsep + os.environ['PATH']):
                process, log = launch_task(state, str(repo), '--help', check='true')
                self.assertNotEqual(process.wait(timeout=20), 0)
            self.assertIn('Run ', log.read_text())

    def test_web_serve_toggle_from_tui(self):
        class Curses:
            error = RuntimeError
            A_BOLD, A_DIM, A_REVERSE = 1, 2, 4
            KEY_UP, KEY_DOWN, KEY_PPAGE, KEY_NPAGE, KEY_ENTER, KEY_LEFT, KEY_RIGHT = 259, 258, 339, 338, 343, 260, 261
            @staticmethod
            def curs_set(_): pass
        class Screen:
            def __init__(self, keys): self.keys, self.lines = list(keys), []
            def keypad(self, _): pass
            def timeout(self, _): pass
            def getmaxyx(self): return (40, 140)
            def erase(self): pass
            def addstr(self, y, x, line, style=0): self.lines.append(line)
            def refresh(self): pass
            def getch(self): return self.keys.pop(0)
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            home = root / 'state'
            home.mkdir()
            repo = root / 'repo'
            repo.mkdir()
            import socket
            with socket.socket() as sock:
                sock.bind(('127.0.0.1', 0))
                port = sock.getsockname()[1]
            screen = Screen([ord('w'), ord('w'), ord('y'), ord('q')])
            with patch('run_server.detect_tailscale_ip', return_value='100.64.0.8'), \
                 patch('run_server.getpass.getuser', return_value='tester'):
                browse(Curses, screen, lambda *a, **k: [], lambda _: '', str(repo),
                       toolbelt_home=home, launch_repo=str(repo), serve_port=port)
            text = '\n'.join(screen.lines)
            self.assertIn('Web serve', text)
            self.assertIn('100.64.0.8', text)

