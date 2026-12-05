from contextlib import closing
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile
import time
import unittest


CLI = Path(__file__).with_name("toolbelt.py").resolve()


class PixtuoidWatchTest(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.repo = self.root / "repo"
        self.repo.mkdir()
        self.database = self.root / "state" / "runs.db"
        self.directory = self.root / "pixtuoid"
        self.env = dict(os.environ, TOOLBELT_HOME=str(self.database.parent))
        self.run = self.atb("start", "PRIVATE request", "--criterion", "PRIVATE criterion",
                            "--check", "true").stdout.strip()
        self.snapshot = self.directory / f"{self.run}.json"

    def command(self, *arguments):
        return [sys.executable, "-B", CLI, *arguments]

    def atb(self, *arguments, check=True):
        return subprocess.run(self.command(*arguments), cwd=self.repo, env=self.env,
                              check=check, capture_output=True, text=True)

    def write(self, phase, *events):
        with closing(sqlite3.connect(self.database)) as db, db:
            db.execute("UPDATE runs SET phase=? WHERE id=?", (phase, self.run))
            db.executemany("INSERT INTO events(task,kind,data) VALUES(?,?,?)",
                           [(self.run, kind, json.dumps(data)) for kind, data in events])

    def expect(self, phase, status, test=None, draft_pr=False):
        expected = dict(schema_version=1, run=self.run, phase=phase, status=status,
                        test=test, draft_pr=draft_pr)
        until = time.monotonic() + 6
        actual = None
        while time.monotonic() < until:
            if self.snapshot.exists():
                actual = json.loads(self.snapshot.read_text())
                if actual == expected:
                    return
            time.sleep(0.02)
        self.assertEqual(actual, expected)

    def test_live_interruption_retry_and_independent_result(self):
        with subprocess.Popen(self.command("watch", self.run, "--pixtuoid", self.directory),
                              cwd=self.repo, env=self.env, stderr=subprocess.PIPE) as process:
            try:
                self.expect("explore", "pending")
                first = dict(phase="implement", invocation="first", harness="opencode")
                self.write("implement", ("attempt_started", first))
                self.expect("implement", "running")
                self.write("implement", ("attempt_finished", dict(first, outcome="interrupted",
                                                                    diagnostic="PRIVATE logs")))
                self.expect("implement", "blocked")
                second = dict(first, invocation="second")
                self.write("implement", ("attempt_started", second),
                           ("attempt_finished", dict(first, outcome="failed")))
                self.expect("implement", "running")
                self.write("review", ("attempt_finished", dict(second, outcome="accepted")),
                           ("phase_finished", dict(phase="test", passed=True)))
                self.expect("review", "pending", "pass")
                self.write("implement", ("phase_finished", dict(phase="review", passed=False)))
                self.expect("implement", "blocked", "pass")
                self.write("completed", ("handoff", dict(phase="document")),
                           ("pr_published", dict(url="PRIVATE URL")))
                self.expect("completed", "completed", "pass", draft_pr=True)
            finally:
                process.terminate()
                process.communicate(timeout=5)

    def test_once_replays_failed_check_without_modifying_database(self):
        self.write("implement", ("phase_finished", dict(phase="test", passed=False)))
        before = self.database.read_bytes()
        self.atb("watch", self.run, "--pixtuoid", self.directory, "--once")
        self.expect("implement", "blocked", "fail")
        self.assertEqual(self.database.read_bytes(), before)

    def test_pixel_agents_uses_the_same_local_snapshot(self):
        self.write("completed", ("phase_finished", dict(phase="test", passed=True)))
        self.atb("watch", self.run, "--pixel-agents", self.directory, "--once")
        self.expect("completed", "completed", "pass")

    def test_legacy_verify_distinguishes_command_result_from_review_verdict(self):
        self.write("implement", ("verified", dict(phase="verify", verdict="repair", exit_code=0,
                                                  before={}, after={})))
        self.atb("watch", self.run, "--pixtuoid", self.directory, "--once")
        self.expect("implement", "blocked", "pass")

    def test_rejects_path_like_id_and_conflicting_visualizers(self):
        result = self.atb("watch", "../outside", "--pixtuoid", self.directory, "--once",
                          check=False)
        self.assertNotEqual(result.returncode, 0)
        self.assertFalse(self.directory.exists())
        result = self.atb("watch", self.run, "--pixtuoid", self.directory, "--office",
                          "http://localhost:5174", "--once", check=False)
        self.assertEqual(result.returncode, 2)
