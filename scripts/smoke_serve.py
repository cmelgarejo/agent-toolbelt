#!/usr/bin/env python3
"""Integrated smoke for serve + visibility across CLI and HTTP."""

from contextlib import closing
from http.client import HTTPConnection
from pathlib import Path
import json
import sqlite3
import subprocess
import sys
import tempfile
import threading
import time

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from run_admin import ensure_run_admin_schema
from run_server import HOST, create_server
from test_run_admin import LEGACY_SCHEMA, seed_run


def main():
    with tempfile.TemporaryDirectory(prefix="atb-smoke-serve-") as directory:
        root = Path(directory)
        home = root / "state"
        home.mkdir()
        repo = root / "repo"
        repo.mkdir()
        subprocess.run(["git", "init"], cwd=repo, check=True, capture_output=True)
        subprocess.run(["git", "commit", "--allow-empty", "-m", "init"], cwd=repo,
                       check=True, capture_output=True)
        db_path = home / "runs.db"
        with closing(sqlite3.connect(db_path)) as db:
            db.row_factory = sqlite3.Row
            db.executescript(LEGACY_SCHEMA)
            ensure_run_admin_schema(db)
            seed_run(db, "web-run", repo, phase="completed", request="Smoke web run")
            seed_run(db, "wt-run", root / "worktrees" / "wt", phase="implement",
                     request="Worktree run",
                     worktree={"source": str(repo), "path": str(root / "worktrees" / "wt"),
                               "branch": "atb/wt"})
        import socket
        with socket.socket() as sock:
            sock.bind((HOST, 0))
            port = sock.getsockname()[1]
        server, state = create_server(home, repo, port)
        thread = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.1},
                                  daemon=True)
        thread.start()
        try:
            code = state.bootstrap_code
            connection = HTTPConnection(HOST, port, timeout=5)
            body = json.dumps({"code": code}).encode()
            connection.request(
                "POST", "/api/v1/session", body=body,
                headers={"Host": f"{HOST}:{port}", "Origin": f"http://{HOST}:{port}",
                         "Content-Type": "application/json", "X-ATB-Request": "1",
                         "Content-Length": str(len(body))})
            response = connection.getresponse()
            assert response.status == 200, response.read()
            cookie = dict(response.getheaders()).get("Set-Cookie", "").split(";", 1)[0]
            connection.close()

            connection = HTTPConnection(HOST, port, timeout=5)
            connection.request("GET", "/", headers={"Host": f"{HOST}:{port}"})
            home_page = connection.getresponse().read().decode()
            connection.close()
            assert "app.js" in home_page

            connection = HTTPConnection(HOST, port, timeout=5)
            connection.request("GET", "/api/v1/snapshot?view=visible",
                               headers={"Host": f"{HOST}:{port}", "Cookie": cookie})
            payload = json.loads(connection.getresponse().read())
            connection.close()
            ids = {row["id"] for row in payload["runs"]}
            assert "web-run" in ids and "wt-run" in ids

            env = dict(**{k: v for k, v in __import__("os").environ.items()},
                       TOOLBELT_HOME=str(home))
            subprocess.run([sys.executable, "-B", str(ROOT / "toolbelt.py"), "archive", "web-run"],
                           env=env, check=True, capture_output=True)

            with closing(sqlite3.connect(db_path)) as db:
                db.execute("INSERT INTO events(task,kind,data) VALUES(?,?,?)",
                           ("wt-run", "phase_finished", json.dumps({"phase": "implement"})))
                db.commit()

            connection = HTTPConnection(HOST, port, timeout=5)
            connection.request(
                "POST", "/api/v1/runs/web-run/actions",
                body=json.dumps({"action": "restore", "expected_revision": 1}).encode(),
                headers={"Host": f"{HOST}:{port}", "Origin": f"http://{HOST}:{port}",
                         "Content-Type": "application/json", "X-ATB-Request": "1",
                         "Cookie": cookie})
            restored = json.loads(connection.getresponse().read())
            connection.close()
            assert restored["visibility"] == "visible"

            listed = subprocess.run(
                [sys.executable, "-B", str(ROOT / "toolbelt.py"), "runs", "--repo", str(repo)],
                env=env, check=True, capture_output=True, text=True)
            assert "web-run" in listed.stdout
            print("smoke_serve ok")
        finally:
            state.stopping.set()
            server.shutdown()
            server.server_close()
            thread.join(timeout=3)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
