from contextlib import closing
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
from queue import Queue
import signal
import sqlite3
import subprocess
import sys
import tempfile
from threading import Thread
import unittest

from office_watch import apply_event, office_origin


CLI = Path(__file__).with_name("toolbelt.py").resolve()


class OfficeWatchTest(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.repo = self.root / "repo"
        self.repo.mkdir()
        self.state = self.root / "state"
        self.env = dict(os.environ, TOOLBELT_HOME=str(self.state), OFFICE_API_TOKEN="test-office-token")
        start = subprocess.run([sys.executable, "-B", CLI, "start", "PRIVATE request",
                                "--criterion", "PRIVATE criterion", "--check", "true"],
                               cwd=self.repo, env=self.env, check=True, capture_output=True, text=True)
        self.run_id = start.stdout.strip()
        self.requests = Queue()
        requests = self.requests

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self):
                payload = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                requests.put((self.path, payload, self.headers.get("X-Office-Token")))
                if getattr(self.server, "fail_next", False):
                    self.server.fail_next = False
                    self.send_response(503)
                else:
                    self.send_response(204)
                self.end_headers()

            def log_message(self, *_args):
                pass

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.addCleanup(self.server.server_close)
        thread = Thread(target=self.server.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(self.server.shutdown)
        self.origin = f"http://127.0.0.1:{self.server.server_port}"

    def write(self, phase, *events):
        with closing(sqlite3.connect(self.state / "runs.db")) as db, db:
            db.execute("UPDATE runs SET phase=? WHERE id=?", (phase, self.run_id))
            db.executemany("INSERT INTO events(task,kind,data) VALUES(?,?,?)",
                           [(self.run_id, kind, json.dumps(data)) for kind, data in events])

    def watch(self, *extra):
        return [sys.executable, "-B", CLI, "watch", self.run_id, "--office", self.origin, *extra]

    def expect_status(self, phase, role, status):
        route, payload, token = self.requests.get(timeout=8)
        self.assertEqual((route, token), ("/api/status", "test-office-token"))
        self.assertEqual(payload["workflow"], f"atb {self.run_id} / {phase}")
        self.assertEqual(set(payload), {"type", "workflow", "agents"})
        agents = {agent["role"]: agent for agent in payload["agents"]}
        self.assertEqual(agents[role], {"role": role, "task": phase, "status": status})
        self.assertNotIn("PRIVATE", json.dumps(payload))
        return agents

    def test_watch_reports_interruption_resume_check_and_actual_publication(self):
        self.write("implement", ("attempt_started", {"phase": "implement", "harness": "codex"}))
        self.server.fail_next = True
        with subprocess.Popen(self.watch(), cwd=self.repo, env=self.env,
                              stdout=subprocess.PIPE, stderr=subprocess.PIPE) as process:
            try:
                self.expect_status("implement", "dev", "working")
                self.expect_status("implement", "dev", "working")
                self.write("implement", ("attempt_finished", {
                    "phase": "implement", "outcome": "interrupted", "diagnostic": "PRIVATE log"
                }))
                self.expect_status("implement", "dev", "blocked")
                self.write("implement", ("attempt_started", {"phase": "implement"}))
                self.expect_status("implement", "dev", "working")
                self.write("test", ("attempt_finished", {"phase": "implement", "outcome": "accepted"}))
                self.expect_status("test", "qa", "idle")
                self.write("review",
                           ("checked", {"phase": "test", "check": "test", "passed": True,
                                        "command": "PRIVATE command", "output_tail": "PRIVATE output"}),
                           ("phase_finished", {"phase": "test", "passed": True}),
                           ("attempt_started", {"phase": "review"}))
                agents = self.expect_status("review", "gate", "working")
                self.assertEqual(agents["qa"]["status"], "done")
                self.assertEqual(agents["qa"]["label"], "Tests passed")
                self.write("completed",
                           ("attempt_finished", {"phase": "review", "outcome": "accepted"}),
                           ("attempt_finished", {"phase": "document", "outcome": "accepted"}))
                route, payload, _ = self.requests.get(timeout=8)
                self.assertEqual(route, "/api/status")
                self.assertTrue(payload["workflow"].endswith("/ completed"))
                agents = {agent["role"]: agent for agent in payload["agents"]}
                self.assertEqual(agents["res"]["label"], "Documentation ready")
                self.assertEqual(agents["ops"]["status"], "idle")
                self.write("completed",
                           ("publication_commit", {"commit": "PRIVATE commit"}),
                           ("pr_published", {"url": "PRIVATE URL"}))
                route, payload, _ = self.requests.get(timeout=8)
                self.assertEqual(route, "/api/status")
                agents = {agent["role"]: agent for agent in payload["agents"]}
                self.assertEqual(agents["pm"]["label"], "Draft PR opened")
                self.assertEqual(agents["qa"]["label"], "Tests passed")
                self.assertEqual(agents["gate"]["status"], "done")
                self.assertNotIn("PRIVATE", json.dumps(payload))
                self.assertTrue(self.requests.empty())
                process.send_signal(signal.SIGINT)
                _, stderr = process.communicate(timeout=5)
                self.assertEqual(process.returncode, 130)
                self.assertIn(b"Agent Virtual Office unavailable, retrying", stderr)
            finally:
                if process.poll() is None:
                    process.kill()

    def test_once_sends_current_status_without_writing_state(self):
        self.write("review", ("checked", {"phase": "test", "check": "test", "passed": True}),
                   ("phase_finished", {"phase": "test", "passed": True}))
        before = (self.state / "runs.db").read_bytes()
        subprocess.run(self.watch("--once"), cwd=self.repo, env=self.env, check=True, capture_output=True)
        self.assertEqual(self.expect_status("review", "gate", "idle")["qa"]["status"], "done")
        self.assertTrue(self.requests.empty())
        self.assertEqual((self.state / "runs.db").read_bytes(), before)

    def test_no_success_notice_for_a_git_commit_or_failed_test(self):
        states = {}
        apply_event(states, "publication_commit", {})
        self.assertEqual(states, {})
        apply_event(states, "checked", {"check": "test", "passed": False})
        self.assertEqual(states, {"test": "blocked"})
        with self.assertRaises(ValueError):
            office_origin("https://user:password@example.com/api/status")
