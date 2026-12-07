"""Tests for shared run visibility and listing."""

from contextlib import closing
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile
import unittest

from run_admin import (apply_visibility, archivable, ensure_run_admin_schema, find_runs,
                       run_history, valid_actions)


CLI = Path(__file__).with_name("toolbelt.py").resolve()

LEGACY_SCHEMA = """
CREATE TABLE IF NOT EXISTS runs(id TEXT PRIMARY KEY, request TEXT, criteria TEXT,
    repo TEXT, baseline TEXT, command TEXT, new_project INTEGER, phase TEXT, turn INTEGER);
CREATE TABLE IF NOT EXISTS events(id INTEGER PRIMARY KEY, task TEXT, kind TEXT,
    timestamp TEXT DEFAULT CURRENT_TIMESTAMP, data TEXT);
CREATE INDEX IF NOT EXISTS task_events ON events(task,id);
CREATE TABLE IF NOT EXISTS logs(id INTEGER PRIMARY KEY, task TEXT, body TEXT);
"""


def connect(path):
    db = sqlite3.connect(path)
    db.row_factory = sqlite3.Row
    return db


def seed_run(db, run_id, repo, phase="completed", request="Ship it",
             worktree=None, events=None):
    db.execute("""INSERT INTO runs(id, request, criteria, repo, baseline, command,
                                   new_project, phase, turn)
                  VALUES(?,?,?,?,?,?,?,?,1)""",
               (run_id, request, '["ok"]', str(repo), "{}", "true", 0, phase))
    started = {"baseline": {}, "recipe": {"name": "sdlc"}}
    if worktree:
        started["worktree"] = worktree
    db.execute("INSERT INTO events(task,kind,data) VALUES(?,?,?)",
               (run_id, "started", json.dumps(started)))
    for kind, data in events or ():
        db.execute("INSERT INTO events(task,kind,data) VALUES(?,?,?)",
                   (run_id, kind, json.dumps(data)))
    db.commit()


class RunAdminTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.repo = self.root / "repo"
        self.repo.mkdir()
        self.db_path = self.root / "runs.db"
        with closing(connect(self.db_path)) as db:
            db.executescript(LEGACY_SCHEMA)

    def tearDown(self):
        self.temp.cleanup()

    def test_migration_is_additive_and_idempotent(self):
        with closing(connect(self.db_path)) as db:
            seed_run(db, "legacy", self.repo)
            ensure_run_admin_schema(db)
            ensure_run_admin_schema(db)
            row = db.execute("SELECT visibility, revision FROM runs WHERE id='legacy'").fetchone()
            self.assertEqual(row["visibility"], "visible")
            self.assertEqual(row["revision"], 0)
            listed = list(find_runs(db, self.repo, False))
            self.assertEqual(listed[0]["id"], "legacy")
            self.assertEqual(listed[0]["visibility"], "visible")
            columns = {row[1] for row in db.execute("PRAGMA table_info(runs)")}
            self.assertTrue({"visibility", "visibility_at", "revision"} <= columns)

    def test_archive_restore_trash_transitions_and_idempotency(self):
        with closing(connect(self.db_path)) as db:
            ensure_run_admin_schema(db)
            seed_run(db, "done", self.repo, phase="completed")
            first = apply_visibility(db, "done", "archive")
            self.assertTrue(first["changed"])
            self.assertEqual(first["visibility"], "archived")
            self.assertEqual(first["revision"], 1)
            again = apply_visibility(db, "done", "archive")
            self.assertFalse(again["changed"])
            self.assertEqual(again["revision"], 1)
            events = [e for e in run_history(db, "done") if e["type"] == "visibility_changed"]
            self.assertEqual(len(events), 1)
            restored = apply_visibility(db, "done", "restore")
            self.assertEqual(restored["visibility"], "visible")
            apply_visibility(db, "done", "archive")
            trashed = apply_visibility(db, "done", "trash")
            self.assertEqual(trashed["visibility"], "trashed")
            from_trash = apply_visibility(db, "done", "restore")
            self.assertEqual(from_trash["visibility"], "archived")
            self.assertEqual(list(find_runs(db, self.repo, False, view="trashed")), [])
            self.assertEqual(list(find_runs(db, self.repo, False, view="archived"))[0]["id"], "done")

    def test_revision_conflict_and_active_run_rejection(self):
        with closing(connect(self.db_path)) as db:
            ensure_run_admin_schema(db)
            seed_run(db, "active", self.repo, phase="implement",
                     events=[("attempt_started", {"phase": "implement", "attempt": "a"})])
            with self.assertRaisesRegex(ValueError, "not_archivable"):
                apply_visibility(db, "active", "archive")
            seed_run(db, "waiting", self.repo, phase="completed",
                     events=[("approval_requested",
                              {"phase": "plan", "attempt": "x", "log": 1, "next": "implement"})])
            # completed with pending approval is still not archivable
            with self.assertRaisesRegex(ValueError, "not_archivable"):
                apply_visibility(db, "waiting", "archive")
            seed_run(db, "done", self.repo, phase="abandoned")
            with self.assertRaisesRegex(ValueError, "revision_conflict"):
                apply_visibility(db, "done", "archive", expected_revision=9)
            apply_visibility(db, "done", "archive", expected_revision=0)
            seed_run(db, "vis", self.repo, phase="completed")
            with self.assertRaisesRegex(ValueError, "invalid_transition"):
                apply_visibility(db, "vis", "trash")

    def test_open_attempt_blocks_archive(self):
        with closing(connect(self.db_path)) as db:
            ensure_run_admin_schema(db)
            seed_run(db, "open", self.repo, phase="completed",
                     events=[("attempt_started", {"phase": "document", "attempt": "a"})])
            self.assertFalse(archivable("completed", run_history(db, "open")))
            with self.assertRaisesRegex(ValueError, "not_archivable"):
                apply_visibility(db, "open", "archive")

    def test_worktree_scope_and_references_preserved(self):
        other = self.root / "other"
        other.mkdir()
        with closing(connect(self.db_path)) as db:
            ensure_run_admin_schema(db)
            seed_run(db, "wt", self.root / "worktrees" / "wt", phase="completed",
                     worktree={"source": str(self.repo), "path": str(self.root / "worktrees" / "wt"),
                               "branch": "atb/wt"})
            seed_run(db, "foreign", other, phase="completed")
            db.execute("INSERT INTO logs(task, body) VALUES(?, ?)", ("wt", "keep me"))
            db.commit()
            scoped = {row["id"] for row in find_runs(db, self.repo, False)}
            self.assertEqual(scoped, {"wt"})
            apply_visibility(db, "wt", "archive")
            row = db.execute("SELECT * FROM runs WHERE id='wt'").fetchone()
            self.assertEqual(row["phase"], "completed")
            self.assertEqual(row["visibility"], "archived")
            started = db.execute("SELECT data FROM events WHERE task='wt' AND kind='started'").fetchone()
            self.assertIn("worktree", json.loads(started[0]))
            self.assertEqual(db.execute("SELECT body FROM logs WHERE task='wt'").fetchone()[0], "keep me")
            self.assertEqual(valid_actions("archived", "completed", []), ["restore", "trash"])

    def test_cli_list_and_mutations(self):
        env = dict(os.environ, TOOLBELT_HOME=str(self.root / "state"))
        state = Path(env["TOOLBELT_HOME"])
        state.mkdir()
        db_path = state / "runs.db"
        with closing(connect(db_path)) as db:
            db.executescript(LEGACY_SCHEMA)
            ensure_run_admin_schema(db)
            seed_run(db, "cli-run", self.repo, phase="completed", request="Archive me please")
        listed = subprocess.run([sys.executable, "-B", str(CLI), "runs", "--repo", str(self.repo)],
                                env=env, capture_output=True, text=True, check=True)
        self.assertIn("cli-run", listed.stdout)
        self.assertIn("visible", listed.stdout)
        archived = subprocess.run([sys.executable, "-B", str(CLI), "archive", "cli-run"],
                                  env=env, capture_output=True, text=True, check=True)
        self.assertIn("archived", archived.stdout)
        view = subprocess.run([sys.executable, "-B", str(CLI), "runs", "--repo", str(self.repo),
                               "--view", "archived", "--query", "Archive"],
                              env=env, capture_output=True, text=True, check=True)
        self.assertIn("cli-run", view.stdout)
        denied = subprocess.run([sys.executable, "-B", str(CLI), "trash", "cli-run"],
                                env=env, capture_output=True, text=True)
        self.assertEqual(denied.returncode, 2)
        self.assertIn("--yes", denied.stderr)
        trashed = subprocess.run([sys.executable, "-B", str(CLI), "trash", "cli-run", "--yes"],
                                 env=env, capture_output=True, text=True, check=True)
        self.assertIn("trashed", trashed.stdout)
        status = subprocess.run([sys.executable, "-B", str(CLI), "status", "cli-run"],
                                env=env, capture_output=True, text=True, check=True)
        self.assertIn("completed", status.stdout)
        report = subprocess.run([sys.executable, "-B", str(CLI), "report", "cli-run"],
                                env=env, capture_output=True, text=True, check=True)
        self.assertIn("cli-run", report.stdout)


class TerminalVisibilityTest(unittest.TestCase):
    def test_view_search_menu_and_neighbor_selection(self):
        from terminal_ui import browse

        class Curses:
            error = RuntimeError
            A_BOLD, A_DIM, A_REVERSE = 1, 2, 4
            KEY_UP, KEY_DOWN, KEY_PPAGE, KEY_NPAGE, KEY_ENTER, KEY_LEFT, KEY_RIGHT = 259, 258, 339, 338, 343, 260, 261

            @staticmethod
            def curs_set(_):
                pass

        class Screen:
            def __init__(self, keys, size=(24, 100)):
                self.keys, self.size, self.lines, self.frames = list(keys), size, [], []

            def keypad(self, _):
                pass

            def getmaxyx(self):
                return self.size

            def erase(self):
                self.lines = []

            def addstr(self, y, x, line, style=0):
                self.lines.append(line)

            def refresh(self):
                self.frames.append("\n".join(self.lines))

            def getch(self):
                return self.keys.pop(0)

        runs = [
            {"id": "keep", "phase": "completed", "workflow": "sdlc", "request": "Keep me",
             "visibility": "visible", "revision": 0},
            {"id": "gone", "phase": "completed", "workflow": "sdlc", "request": "Archive me",
             "visibility": "visible", "revision": 0},
        ]
        mutations = []

        def load_runs(view="visible", query=""):
            items = [row for row in runs if row["visibility"] == (
                "trashed" if view == "trashed" else
                "archived" if view == "archived" else "visible")]
            if view == "finished":
                items = [row for row in items if row["phase"] in ("completed", "abandoned")]
            if query:
                items = [row for row in items if query.casefold() in row["id"] or query.casefold() in row["request"].casefold()]
            return list(items)

        def mutate(run_id, action):
            mutations.append((run_id, action))
            row = next(item for item in runs if item["id"] == run_id)
            if action == "archive":
                row["visibility"] = "archived"
            return {"id": run_id, "visibility": row["visibility"], "revision": 1, "changed": True}

        screen = Screen([ord("v"), ord("v"), ord("/"), *map(ord, "gone"), 10,
                         ord("m"), 27, ord("m"), 10, ord("q")])
        browse(Curses, screen, load_runs, lambda _: "", "repo",
               lambda *_: [], mutate_run=mutate)
        joined = "\n".join(screen.frames)
        self.assertIn("Finished", joined)
        self.assertIn("gone", joined)
        self.assertEqual(mutations, [("gone", "archive")])
        self.assertEqual(runs[1]["visibility"], "archived")

        # Cancel trash confirmation writes nothing.
        runs[1]["visibility"] = "archived"
        mutations.clear()
        screen = Screen([ord("v"), ord("v"), ord("v"),  # archived view
                         ord("m"), curses_down := 258, 10, 27, ord("q")])
        browse(Curses, screen, load_runs, lambda _: "", "repo",
               lambda *_: [], mutate_run=mutate)
        self.assertEqual(mutations, [])

        # Neighbor selection after selected row leaves the view.
        runs[0]["visibility"] = "visible"
        runs[1]["visibility"] = "visible"
        loads = 0

        def shrinking(view="visible", query=""):
            nonlocal loads
            loads += 1
            if loads == 1:
                return list(runs)
            return [runs[0]]

        screen = Screen([ord("j"), ord("r"), ord("q")], size=(9, 100))
        browse(Curses, screen, shrinking, lambda _: "", "repo", lambda *_: [])
        self.assertTrue(any("keep" in frame for frame in screen.frames))
        self.assertTrue(any("· keep" in frame or "keep" in frame for frame in screen.frames))


if __name__ == "__main__":
    unittest.main()
