"""Tests for the loopback ATB HTTP API and SSE stream."""

from contextlib import closing
from http.client import HTTPConnection
from io import StringIO
from pathlib import Path
from unittest import mock
import errno
import json
import sqlite3
import sys
import tempfile
import threading
import time
import unittest

from run_admin import ensure_run_admin_schema
from run_server import HOST, ServeHTTPServer, create_server, is_client_disconnect
from test_run_admin import LEGACY_SCHEMA, seed_run


class RunServerTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.home = self.root / "state"
        self.home.mkdir()
        self.repo = self.root / "repo"
        self.repo.mkdir()
        self.other = self.root / "other"
        self.other.mkdir()
        self.db_path = self.home / "runs.db"
        with closing(sqlite3.connect(self.db_path)) as db:
            db.row_factory = sqlite3.Row
            db.executescript(LEGACY_SCHEMA)
            ensure_run_admin_schema(db)
            seed_run(db, "local-run", self.repo, phase="completed", request="Local completed run")
            seed_run(db, "foreign-run", self.other, phase="completed", request="Other repo")
            seed_run(db, "active-run", self.repo, phase="implement", request="Still running")
        self.port = self._free_port()
        self.server, self.state = create_server(self.home, self.repo, self.port)
        self.thread = threading.Thread(target=self.server.serve_forever, kwargs={"poll_interval": 0.1},
                                       daemon=True)
        self.thread.start()
        self.code = self.state.bootstrap_code
        self.cookie = self._exchange(self.code)

    def tearDown(self):
        self.state.stopping.set()
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=3)
        self.temp.cleanup()

    def _free_port(self):
        import socket
        with socket.socket() as sock:
            sock.bind((HOST, 0))
            return sock.getsockname()[1]

    def _request(self, method, path, body=None, headers=None, cookie=None):
        connection = HTTPConnection(HOST, self.port, timeout=5)
        header = {
            "Host": f"{HOST}:{self.port}",
            "Origin": f"http://{HOST}:{self.port}",
            "X-ATB-Request": "1",
        }
        if cookie:
            header["Cookie"] = f"atb_session={cookie}"
        if headers:
            header.update(headers)
        payload = None
        if body is not None:
            payload = json.dumps(body).encode()
            header["Content-Type"] = "application/json"
            header["Content-Length"] = str(len(payload))
        connection.request(method, path, body=payload, headers=header)
        response = connection.getresponse()
        data = response.read()
        headers_out = {key.lower(): value for key, value in response.getheaders()}
        connection.close()
        return response.status, headers_out, data

    def _exchange(self, code):
        status, headers, body = self._request("POST", "/api/v1/session", {"code": code})
        self.assertEqual(status, 200, body)
        cookie = None
        raw = headers.get("set-cookie", "")
        if raw.startswith("atb_session="):
            cookie = raw.split(";", 1)[0].split("=", 1)[1]
        self.assertIsNotNone(cookie)
        return cookie

    def test_auth_host_origin_and_scope(self):
        status, _, body = self._request("GET", "/api/v1/snapshot")
        self.assertEqual(status, 401)
        status, _, body = self._request("GET", "/api/v1/snapshot?code=nope", cookie=self.cookie)
        self.assertEqual(status, 400)
        status, _, _ = self._request("POST", "/api/v1/session", {"code": self.code})
        self.assertEqual(status, 401)
        status, _, _ = self._request("GET", "/api/v1/snapshot", cookie=self.cookie,
                                     headers={"Host": "evil.example"})
        self.assertEqual(status, 403)
        status, headers, body = self._request("GET", "/api/v1/snapshot?view=visible",
                                              cookie=self.cookie)
        self.assertEqual(status, 200)
        self.assertNotIn("access-control-allow-origin", headers)
        payload = json.loads(body)
        ids = {row["id"] for row in payload["runs"]}
        self.assertIn("local-run", ids)
        self.assertIn("active-run", ids)
        self.assertNotIn("foreign-run", ids)
        status, _, _ = self._request("GET", "/api/v1/runs/foreign-run", cookie=self.cookie)
        self.assertEqual(status, 404)

    def test_actions_concurrency_and_conflicts(self):
        status, _, body = self._request("GET", "/api/v1/runs/local-run", cookie=self.cookie)
        self.assertEqual(status, 200)
        revision = json.loads(body)["revision"]
        results = []

        def archive():
            results.append(self._request(
                "POST", "/api/v1/runs/local-run/actions",
                {"action": "archive", "expected_revision": revision},
                cookie=self.cookie))

        threads = [threading.Thread(target=archive) for _ in range(2)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
        statuses = sorted(item[0] for item in results)
        self.assertEqual(statuses, [200, 409])
        with closing(sqlite3.connect(self.db_path)) as db:
            count = db.execute(
                "SELECT COUNT(*) FROM events WHERE task=? AND kind='visibility_changed'",
                ("local-run",)).fetchone()[0]
        self.assertEqual(count, 1)
        status, _, body = self._request(
            "POST", "/api/v1/runs/active-run/actions",
            {"action": "archive", "expected_revision": 0}, cookie=self.cookie)
        self.assertEqual(status, 409)
        self.assertEqual(json.loads(body)["error"]["code"], "not_archivable")

    def test_sse_replay_dedupe_reset_and_shutdown(self):
        status, _, body = self._request("GET", "/api/v1/snapshot", cookie=self.cookie)
        cursor = json.loads(body)["cursor"]
        with closing(sqlite3.connect(self.db_path)) as db:
            db.execute("INSERT INTO events(task,kind,data) VALUES(?,?,?)",
                       ("local-run", "phase_finished", json.dumps({"phase": "review"})))
            db.execute("INSERT INTO events(task,kind,data) VALUES(?,?,?)",
                       ("foreign-run", "phase_finished", json.dumps({"phase": "review"})))
            db.commit()
            mid = db.execute("SELECT MAX(id) FROM events").fetchone()[0]
        seen = []

        connection = HTTPConnection(HOST, self.port, timeout=5)
        connection.putrequest("GET", f"/api/v1/events?after={cursor}")
        connection.putheader("Host", f"{HOST}:{self.port}")
        connection.putheader("Cookie", f"atb_session={self.cookie}")
        connection.putheader("Accept", "text/event-stream")
        connection.endheaders()
        response = connection.getresponse()
        self.assertEqual(response.status, 200)
        buffer = b""
        deadline = time.monotonic() + 3
        while time.monotonic() < deadline and len(seen) < 1:
            chunk = response.read(1)
            if not chunk:
                break
            buffer += chunk
            while b"\n\n" in buffer:
                block, buffer = buffer.split(b"\n\n", 1)
                event_id = event = data = None
                for line in block.decode().split("\n"):
                    if line.startswith("id: "):
                        event_id = int(line[4:])
                    elif line.startswith("event: "):
                        event = line[7:]
                    elif line.startswith("data: "):
                        data = json.loads(line[6:])
                if event == "run.changed":
                    seen.append((event_id, data["run_id"], data["kind"]))
        connection.close()
        self.assertTrue(seen)
        self.assertTrue(all(item[1] != "foreign-run" for item in seen))
        last_id = seen[-1][0]

        with closing(sqlite3.connect(self.db_path)) as db:
            db.execute("INSERT INTO events(task,kind,data) VALUES(?,?,?)",
                       ("local-run", "attempt_finished", json.dumps({"phase": "review"})))
            db.commit()

        connection = HTTPConnection(HOST, self.port, timeout=2)
        connection.putrequest("GET", f"/api/v1/events?after={last_id - 1}")
        connection.putheader("Host", f"{HOST}:{self.port}")
        connection.putheader("Cookie", f"atb_session={self.cookie}")
        connection.putheader("Last-Event-ID", str(last_id))
        connection.endheaders()
        response = connection.getresponse()
        buffer = b""
        deadline = time.monotonic() + 1.5
        while time.monotonic() < deadline:
            try:
                chunk = response.read(1)
            except TimeoutError:
                break
            if not chunk:
                break
            buffer += chunk
            if b"\n\n" in buffer and b"run.changed" in buffer:
                break
        connection.close()
        text = buffer.decode(errors="replace")
        self.assertNotIn(f"id: {last_id}\n", text)
        self.assertIn("attempt_finished", text)

        connection = HTTPConnection(HOST, self.port, timeout=2)
        connection.putrequest("GET", f"/api/v1/events?after={mid + 1000}")
        connection.putheader("Host", f"{HOST}:{self.port}")
        connection.putheader("Cookie", f"atb_session={self.cookie}")
        connection.endheaders()
        response = connection.getresponse()
        reset_body = b""
        deadline = time.monotonic() + 1.5
        while time.monotonic() < deadline and b"\n\n" not in reset_body:
            try:
                chunk = response.read(1)
            except TimeoutError:
                break
            if not chunk:
                break
            reset_body += chunk
        connection.close()
        reset_text = reset_body.decode()
        self.assertEqual(response.status, 200)
        self.assertIn("event: reset", reset_text)
        self.assertNotIn("attempt_finished", reset_text)

        started = time.monotonic()
        self.state.stopping.set()
        self.server.shutdown()
        self.assertLess(time.monotonic() - started, 3)

    def test_client_disconnect_is_silent_on_stderr(self):
        self.assertTrue(is_client_disconnect(ConnectionResetError(errno.ECONNRESET, "reset")))
        self.assertTrue(is_client_disconnect(BrokenPipeError(errno.EPIPE, "pipe")))
        self.assertTrue(is_client_disconnect(OSError(errno.ECONNRESET, "reset")))
        self.assertFalse(is_client_disconnect(ValueError("boom")))
        self.assertIsInstance(self.server, ServeHTTPServer)

        captured = StringIO()
        with mock.patch.object(sys, "stderr", captured):
            try:
                raise ConnectionResetError(errno.ECONNRESET, "Connection reset by peer")
            except ConnectionResetError:
                self.server.handle_error(None, (HOST, 1))
        self.assertEqual(captured.getvalue(), "")

        with mock.patch.object(sys, "stderr", captured):
            try:
                raise RuntimeError("unexpected serve failure")
            except RuntimeError:
                self.server.handle_error(None, (HOST, 1))
        self.assertIn("unexpected serve failure", captured.getvalue())

    def test_access_banner_prefers_tailscale_then_lan(self):
        from run_server import access_banner_lines, print_access_banner

        class Result:
            def __init__(self, code, stdout):
                self.returncode = code
                self.stdout = stdout

        lines = access_banner_lines(
            self.repo, f"http://{HOST}:8765", "secret-code", 8765,
            runner=lambda *a, **k: Result(0, "100.64.1.2\n"), user="demo")
        self.assertEqual(lines[0], f"Serving {self.repo} at http://{HOST}:8765/")
        self.assertEqual(lines[1], "secret-code")
        self.assertEqual(lines[2], "SSH tunnel (Tailscale)")
        self.assertEqual(lines[3], "ssh -N -L 8765:127.0.0.1:8765 demo@100.64.1.2")

        class Fail:
            returncode = 1
            stdout = ""

        with mock.patch("run_server.detect_lan_ip", return_value="192.168.1.40"):
            lines = access_banner_lines(
                self.repo, f"http://{HOST}:8765", "secret-code", 8765,
                runner=lambda *a, **k: Fail(), user="demo")
        self.assertEqual(lines[2], "SSH tunnel (LAN)")
        self.assertEqual(lines[3], "ssh -N -L 8765:127.0.0.1:8765 demo@192.168.1.40")

        with mock.patch("run_server.detect_lan_ip", return_value=None):
            lines = access_banner_lines(
                self.repo, f"http://{HOST}:8765", "secret-code", 8765,
                runner=lambda *a, **k: Fail(), user="demo")
        self.assertEqual(lines[2], "SSH tunnel unavailable (no Tailscale or LAN IPv4)")

        buf = StringIO()
        print_access_banner(
            self.repo, f"http://{HOST}:8765", "secret-code", 8765,
            file=buf, runner=lambda *a, **k: Result(0, "100.64.9.9\n"), user="demo")
        text = buf.getvalue()
        self.assertIn("\nsecret-code\n", text)
        self.assertIn("ssh -N -L 8765:127.0.0.1:8765 demo@100.64.9.9\n", text)

    def test_config_roundtrip_and_worker_requires_managed_process(self):
        import subprocess
        subprocess.run(["git", "init", "-q", "-b", "main", str(self.repo)], check=True)
        (self.repo / "atb.toml").write_text(
            '[checks]\ntest="true"\n[harnesses]\n[skills]\n[phase_skills]\n[tui]\ntheme="midnight"\nlanguage="en"\nrefresh_interval=1\n',
            encoding="utf-8")
        status, _, body = self._request("GET", "/api/v1/config", cookie=self.cookie)
        self.assertEqual(status, 200, body)
        payload = json.loads(body)
        self.assertTrue(payload["fields"])
        values = [field["value"] for field in payload["fields"]]
        for index, field in enumerate(payload["fields"]):
            if field["table"] == "tui" and field["key"] == "refresh_interval":
                values[index] = "2"
        status, _, body = self._request(
            "POST", "/api/v1/config",
            {"revision": payload["revision"], "values": values},
            cookie=self.cookie)
        self.assertEqual(status, 200, body)
        saved = (self.repo / "atb.toml").read_text(encoding="utf-8")
        self.assertIn("refresh_interval", saved)
        status, _, body = self._request(
            "POST", "/api/v1/config",
            {"revision": payload["revision"], "values": values},
            cookie=self.cookie)
        self.assertEqual(status, 409, body)

        status, _, body = self._request(
            "POST", "/api/v1/runs/active-run/worker",
            {"action": "pause"}, cookie=self.cookie)
        self.assertEqual(status, 409, body)
        self.assertEqual(json.loads(body)["error"]["code"], "conflict")

        status, _, body = self._request(
            "POST", "/api/v1/tasks", {"request": ""}, cookie=self.cookie)
        self.assertEqual(status, 400, body)

        status, _, body = self._request("GET", "/api/v1/meta", cookie=self.cookie)
        self.assertEqual(status, 200, body)
        meta = json.loads(body)
        self.assertIn("sdlc", meta["workflows"])
        self.assertEqual(meta["repo"], str(self.repo.resolve()))


if __name__ == "__main__":
    unittest.main()
