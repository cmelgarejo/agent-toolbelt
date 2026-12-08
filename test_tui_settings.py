import json
import os
from pathlib import Path
import sqlite3
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from tui_settings import ConfigForm
from tui_tasks import launch_task
from tui_presentation import dashboard_panels


class SettingsTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.repo = self.root / 'repo'; self.repo.mkdir()
        self.config = self.repo / 'atb.toml'
        subprocess.run(['git', 'init', '-q', '-b', 'main', str(self.repo)], check=True)
        self.original = '# keep this comment\n[checks]\ntest = "true" # QA\n[harnesses]\nplan="codex"\n[skills]\n[phase_skills]\n[custom]\nvalue="retained"\n'
        self.config.write_text(self.original)
        subprocess.run(['git', '-C', str(self.repo), 'add', '.'], check=True)
        subprocess.run(['git', '-C', str(self.repo), '-c', 'user.name=Test', '-c', 'user.email=test@example.invalid', 'commit', '-qm', 'baseline'], check=True)

    def set_field(self, form, table, key, value):
        index = next(i for i, (t, k, _) in enumerate(form.fields) if (t, k) == (table, key))
        form.values[index] = value

    def test_settings_preserve_comments_and_validate_before_write(self):
        import tomllib
        form = ConfigForm(self.repo)
        self.set_field(form, 'checks', 'test', 'python3 -B -m unittest')
        self.set_field(form, 'harnesses', 'plan', 'claude')
        self.set_field(form, 'tui', 'theme', 'neon')
        self.set_field(form, 'tui', 'language', 'es')
        form.save()
        text = self.config.read_text()
        self.assertIn('# keep this comment', text)
        self.assertIn('# QA', text)
        config = tomllib.loads(text)
        self.assertEqual(config['custom']['value'], 'retained')
        self.assertEqual(config['harnesses']['plan'], 'claude')
        before = self.config.read_bytes()
        bad = ConfigForm(self.repo)
        self.set_field(bad, 'harnesses', 'plan', 'imaginary')
        with self.assertRaises(ValueError): bad.save()
        self.assertEqual(self.config.read_bytes(), before)
        self.set_field(bad, 'harnesses', 'plan', 'codex')
        self.set_field(bad, 'tui', 'refresh_interval', 'nan')
        with self.assertRaises(ValueError): bad.save()
        self.assertEqual(self.config.read_bytes(), before)

    def test_stale_settings_and_injection_do_not_overwrite(self):
        form = ConfigForm(self.repo)
        self.config.write_text(self.original + '# concurrent edit\n')
        with self.assertRaises(ValueError): form.save()
        self.assertTrue(self.config.read_text().endswith('# concurrent edit\n'))
        self.assertFalse(self.config.with_suffix('.toml.lock').exists())
        form = ConfigForm(self.repo)
        for invalid in ('bad.name=x', 'unsafe=http://example.com/skill.md', 'unsafe=https://user@example.com/skill.md', 'unsafe=not-markdown.txt'):
            self.set_field(form, 'skills', '+', invalid)
            with self.assertRaises(ValueError): form.save()

    def test_phase_metrics_use_one_line_and_pending_spinner(self):
        row = dict(id='r', request='request', workflow='sdlc', phase='implement')
        execution = dict(phase='implement', role='Developer', harness='codex', status='running', metrics={}, started_at='now')
        panels = dashboard_panels([row], row, [execution], [], language='es', tick=0)
        metrics = panels[2][1]
        self.assertEqual(len(metrics), 2)  # header and a single phase row
        self.assertIn('tokens', metrics[1][0])
        self.assertNotIn('no disponible', metrics[1][0])
        self.assertNotEqual(metrics[1][0], dashboard_panels([row], row, [execution], [], language='es', tick=.15)[2][1][1][0])
        execution.update(status='accepted', metrics={'duration_ms': 2000, 'tokens': {'total': 1000}})
        complete = dashboard_panels([row], row, [execution], [], language='es')[2][1][1][0]
        self.assertIn('2s', complete)
        self.assertIn('1.000 tokens', complete)

    @unittest.skipUnless(os.name == 'posix', 'fixture shell executables require POSIX')
    def test_parallel_tasks_use_distinct_harnesses_and_current_config(self):
        binary = self.root / 'bin'; binary.mkdir()
        for name in ('codex', 'claude'):
            path = binary / name
            path.write_text('#!/bin/sh\necho fixture-' + name + ' >&2\nexit 23\n'); path.chmod(0o755)
        form = ConfigForm(self.repo)
        self.set_field(form, 'harnesses', 'plan', 'claude')
        self.set_field(form, 'tui', 'theme', 'neon')
        form.save()  # deliberately uncommitted
        before = self.config.read_bytes()
        state = self.root / 'state'
        with patch.dict(os.environ, PATH=str(binary) + os.pathsep + os.environ['PATH']):
            first, log1 = launch_task(state, str(self.repo), 'First request', harness='codex')
            second, log2 = launch_task(state, str(self.repo), 'Second request', harness='claude')
            self.assertNotEqual(first.wait(timeout=20), 0)
            self.assertNotEqual(second.wait(timeout=20), 0)
        self.assertIn('fixture-codex', log1.read_text())
        self.assertIn('fixture-claude', log2.read_text())
        with sqlite3.connect(state / 'runs.db') as db:
            rows = db.execute('select repo from runs').fetchall()
            harnesses = [json.loads(row[0])['harness'] for row in db.execute("select data from events where kind='attempt_started'")]
        self.assertEqual(set(harnesses), {'codex', 'claude'})
        self.assertEqual(len({row[0] for row in rows}), 2)
        for (repo,) in rows:
            self.assertNotEqual(Path(repo), self.repo)
            self.assertEqual((Path(repo) / 'atb.toml').read_bytes(), before)
        self.assertEqual(self.config.read_bytes(), before)

    def test_config_modal_save_and_cancel(self):
        from terminal_ui import browse
        class Curses:
            error = RuntimeError
            A_BOLD, A_DIM, A_REVERSE = 1, 2, 4
            KEY_UP, KEY_DOWN, KEY_PPAGE, KEY_NPAGE, KEY_ENTER, KEY_LEFT, KEY_RIGHT = 259, 258, 339, 338, 343, 260, 261
            KEY_F2 = 266
            @staticmethod
            def curs_set(_): pass
        class Screen:
            def __init__(self, keys): self.keys, self.lines = list(keys), []
            def keypad(self, _): pass
            def timeout(self, _): pass
            def getmaxyx(self): return (30, 120)
            def erase(self): pass
            def addstr(self, y, x, text, style=0): self.lines.append(text)
            def refresh(self): pass
            def getch(self): return self.keys.pop(0)
        before = self.config.read_bytes()
        screen = Screen([ord('c'), 21, *map(ord, 'false'), 27, ord('q')])
        browse(Curses, screen, lambda *a, **k: [], lambda _: '', str(self.repo), launch_repo=str(self.repo))
        self.assertEqual(self.config.read_bytes(), before)
        screen = Screen([ord('c'), 21, *map(ord, 'false'), Curses.KEY_F2, ord('q')])
        browse(Curses, screen, lambda *a, **k: [], lambda _: '', str(self.repo), launch_repo=str(self.repo))
        import tomllib
        self.assertEqual(tomllib.loads(self.config.read_text())['checks']['test'], 'false')
        self.assertIn('ATB configuration', '\n'.join(screen.lines))
