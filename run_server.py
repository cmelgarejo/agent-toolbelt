"""Loopback HTTP API and SSE stream for authorized ATB run projections."""

from contextlib import closing
from http.cookies import SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse
import errno
import getpass
import hashlib
import hmac
import ipaddress
import json
import logging
import os
import re
import secrets
import signal
import socket
import sqlite3
import subprocess
import sys
import threading
import time

from atb_resources import resource_root
from agent_events import project_agents
from reporting import render_report
from run_admin import (VIEWS, apply_visibility, ensure_run_admin_schema, find_runs,
                       generation, run_history)

HOST = "127.0.0.1"


def resolve_web_root():
    candidates = (
        resource_root() / "web",
        Path(__file__).resolve().parent / "agent_toolbelt" / "resources" / "web",
    )
    for path in candidates:
        if (path / "index.html").is_file():
            return path
    return candidates[0]


DEFAULT_PORT = 8765
SSE_LIMIT = 8
SSE_POLL = 0.5
SSE_HEARTBEAT = 15.0
SSE_REPLAY_MAX = 500
REPORT_LIMIT = 256 * 1024
BODY_LIMIT = 64 * 1024
LAUNCH_LOG_LIMIT = 65536
REQUEST_HEADER = "1"
STREAM_KINDS = frozenset({
    "started", "phase_finished", "attempt_started", "attempt_finished",
    "visibility_changed", "abandoned",
})
WORKER_ACTIONS = frozenset({"pause", "stop", "continue", "resume"})
IPV4_RE = re.compile(r"^(?:\d{1,3}\.){3}\d{1,3}$")
CLIENT_DISCONNECT = (BrokenPipeError, ConnectionResetError, ConnectionAbortedError)
CLIENT_DISCONNECT_ERRNOS = {
    getattr(errno, name)
    for name in ("ECONNRESET", "EPIPE", "ECONNABORTED", "ENOTCONN", "ESHUTDOWN")
    if getattr(errno, name, None) is not None
}
log = logging.getLogger("atb.serve")


def is_client_disconnect(exc):
    if isinstance(exc, CLIENT_DISCONNECT):
        return True
    if isinstance(exc, OSError):
        return getattr(exc, "errno", None) in CLIENT_DISCONNECT_ERRNOS
    return False


def open_db(home, writable=False):
    path = Path(home) / "runs.db"
    if writable:
        path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        db = sqlite3.connect(path, timeout=1)
    else:
        if not path.is_file():
            path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
            with closing(sqlite3.connect(path)) as bootstrap:
                bootstrap.executescript("""
                    CREATE TABLE IF NOT EXISTS runs(id TEXT PRIMARY KEY, request TEXT, criteria TEXT,
                        repo TEXT, baseline TEXT, command TEXT, new_project INTEGER, phase TEXT, turn INTEGER);
                    CREATE TABLE IF NOT EXISTS events(id INTEGER PRIMARY KEY, task TEXT, kind TEXT,
                        timestamp TEXT DEFAULT CURRENT_TIMESTAMP, data TEXT);
                    CREATE INDEX IF NOT EXISTS task_events ON events(task,id);
                    CREATE TABLE IF NOT EXISTS logs(id INTEGER PRIMARY KEY, task TEXT, body TEXT);
                """)
                ensure_run_admin_schema(bootstrap)
        db = sqlite3.connect(f"file:{path}?mode=ro", uri=True, timeout=1)
    db.row_factory = sqlite3.Row
    return db


def summarize_run(row, metrics=None):
    request = row["request"]
    if len(request) > 240:
        request = request[:237] + "..."
    return {
        "id": row["id"],
        "request": request,
        "workflow": row["workflow"],
        "phase": row["phase"],
        "visibility": row["visibility"],
        "revision": row["revision"],
        "started_at": row["timestamp"],
        "started_id": row.get("started_id"),
        "metrics": metrics,
    }


def detect_tailscale_ip(runner=subprocess.run):
    try:
        result = runner(
            ["tailscale", "ip", "-4"],
            capture_output=True, text=True, timeout=1.5, check=False)
    except (OSError, subprocess.TimeoutExpired):
        return None
    if result.returncode != 0:
        return None
    for line in result.stdout.splitlines():
        candidate = line.strip()
        if IPV4_RE.match(candidate):
            try:
                address = ipaddress.ip_address(candidate)
            except ValueError:
                continue
            if isinstance(address, ipaddress.IPv4Address) and not address.is_loopback:
                return str(address)
    return None


def detect_lan_ip():
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
            sock.connect(("192.0.2.1", 80))
            candidate = sock.getsockname()[0]
    except OSError:
        return None
    try:
        address = ipaddress.ip_address(candidate)
    except ValueError:
        return None
    if isinstance(address, ipaddress.IPv4Address) and not address.is_loopback:
        return str(address)
    return None


def tunnel_endpoint(runner=subprocess.run):
    tailscale = detect_tailscale_ip(runner=runner)
    if tailscale:
        return "Tailscale", tailscale
    lan = detect_lan_ip()
    if lan:
        return "LAN", lan
    return None, None


def access_banner_lines(repo, origin, code, port, runner=subprocess.run, user=None):
    lines = [f"Serving {repo} at {origin}/", str(code)]
    kind, address = tunnel_endpoint(runner=runner)
    if kind and address:
        account = user if user is not None else getpass.getuser()
        lines.append(f"SSH tunnel ({kind})")
        lines.append(f"ssh -N -L {port}:127.0.0.1:{port} {account}@{address}")
    else:
        lines.append("SSH tunnel unavailable (no Tailscale or LAN IPv4)")
    return lines


def print_access_banner(repo, origin, code, port, file=None, runner=subprocess.run, user=None):
    target = sys.stderr if file is None else file
    for line in access_banner_lines(repo, origin, code, port, runner=runner, user=user):
        print(line, file=target, flush=True)


class ServeState:
    def __init__(self, home, repo, port):
        self.home = Path(home)
        self.repo = Path(repo).resolve()
        self.port = port
        self.origin = f"http://{HOST}:{port}"
        self.host_header = f"{HOST}:{port}"
        self.code_hash = None
        self.session_token = None
        self.stopping = threading.Event()
        self.sse_lock = threading.Lock()
        self.sse_count = 0
        self.web_root = resolve_web_root()
        self.worker_lock = threading.Lock()
        self.launches = {}
        self.managed = {}
        self.paused = set()
        self.stopping_workers = set()
        bootstrap = secrets.token_urlsafe(32)
        self.code_hash = hashlib.sha256(bootstrap.encode()).digest()
        self.bootstrap_code = bootstrap

    def consume_code(self, code):
        if self.code_hash is None or not isinstance(code, str):
            return False
        digest = hashlib.sha256(code.encode()).digest()
        if not hmac.compare_digest(digest, self.code_hash):
            return False
        self.code_hash = None
        self.bootstrap_code = None
        self.session_token = secrets.token_urlsafe(32)
        return True

    def check_session(self, token):
        return (self.session_token is not None and isinstance(token, str)
                and hmac.compare_digest(token, self.session_token))

    def register_launch(self, process, path):
        launch_id = Path(path).stem
        with self.worker_lock:
            self.launches[launch_id] = {"process": process, "path": Path(path), "run_id": None}
        return launch_id

    def sync_managed(self):
        with self.worker_lock:
            for launch_id, info in list(self.launches.items()):
                process = info["process"]
                if process.poll() is not None:
                    self.paused.discard(process)
                    self.stopping_workers.discard(process)
                    continue
                if info.get("run_id"):
                    continue
                try:
                    text = info["path"].read_text(encoding="utf-8", errors="replace")[:4096]
                except OSError:
                    continue
                match = re.search(r"^Run ([a-f0-9]+)$", text, re.MULTILINE)
                if match:
                    run_id = match.group(1)
                    info["run_id"] = run_id
                    self.managed[run_id] = process

    def worker_status(self, run_id):
        self.sync_managed()
        with self.worker_lock:
            process = self.managed.get(run_id)
            if process is None or process.poll() is not None:
                return None
            if process in self.stopping_workers:
                return "stopping"
            if process in self.paused:
                return "paused"
            return "running"

    def launch_for_run(self, run_id):
        self.sync_managed()
        with self.worker_lock:
            for launch_id, info in self.launches.items():
                if info.get("run_id") == run_id:
                    return launch_id, info
        return None, None


def scoped_ids(db, repo):
    return {row["id"] for row in find_runs(db, repo, False, view="visible", query="")} | {
        row["id"] for row in find_runs(db, repo, False, view="archived", query="")
    } | {
        row["id"] for row in find_runs(db, repo, False, view="trashed", query="")
    }


def load_metrics(db, run_id):
    from workflow import phase_metrics
    history = run_history(db, run_id)
    metrics = phase_metrics(history)
    return metrics or None


def build_snapshot(state, view, query):
    with closing(open_db(state.home)) as db:
        db.execute("BEGIN")
        cursor = db.execute("SELECT MAX(id) FROM events").fetchone()[0] or 0
        gen = generation(db)
        runs = []
        for row in find_runs(db, state.repo, False, view=view, query=query):
            runs.append(summarize_run(row, load_metrics(db, row["id"])))
        db.execute("COMMIT")
        return {"cursor": cursor, "generation": gen, "runs": runs}


def build_run_page(state, view, query, limit, before):
    with closing(open_db(state.home)) as db:
        items = list(find_runs(db, state.repo, False, view=view, query=query))
        if before is not None:
            items = [row for row in items if row["started_id"] < before]
        page = items[:limit]
        next_before = page[-1]["started_id"] if len(items) > limit else None
        runs = [summarize_run(row, load_metrics(db, row["id"])) for row in page]
        return {"runs": runs, "next_before": next_before}


def build_run_detail(state, run_id):
    from workflow import run_status
    with closing(open_db(state.home)) as db:
        row = db.execute("SELECT * FROM runs WHERE id=?", (run_id,)).fetchone()
        if row is None:
            return None
        history = run_history(db, run_id)
        started = next((item for item in history if item["type"] == "started"), {})
        from run_admin import run_in_scope
        if not run_in_scope(row, started, state.repo, False):
            return None
        status = run_status(row, history)
        agents = project_agents(history, run_id)
        executions = []
        for item in agents["executions"]:
            executions.append({
                "execution_id": item.get("execution_id"),
                "role": item.get("role"),
                "harness": item.get("harness"),
                "status": item.get("status"),
                "liveness": item.get("liveness"),
                "phase": item.get("phase"),
                "started_at": item.get("started_at"),
                "finished_at": item.get("finished_at"),
                "metrics": item.get("metrics") or None,
            })
        attempts = []
        for event in history:
            if event["type"] not in ("attempt_started", "attempt_finished"):
                continue
            attempts.append({
                "kind": event["type"],
                "phase": event.get("phase"),
                "timestamp": event.get("timestamp"),
                "passed": event.get("passed"),
                "outcome": event.get("outcome"),
            })
        worker = state.worker_status(run_id)
        phase = status["phase"]
        resumable = worker is None and phase not in ("completed", "done", "abandoned")
        launch_id, _ = state.launch_for_run(run_id)
        return {
            "id": run_id,
            "request": status["request"],
            "phase": phase,
            "visibility": row["visibility"] if row["visibility"] is not None else "visible",
            "revision": int(row["revision"] or 0),
            "stop_reason": status.get("stop_reason"),
            "pending_approval": bool(status.get("pending_approval")),
            "workflow": (status.get("recipe") or {}).get("name"),
            "phase_metrics": status.get("phase_metrics") or None,
            "executions": executions,
            "attempts": attempts,
            "worker": worker,
            "resumable": resumable,
            "launch_id": launch_id,
        }


def build_report(state, run_id):
    from workflow import run_status
    with closing(open_db(state.home)) as db:
        row = db.execute("SELECT * FROM runs WHERE id=?", (run_id,)).fetchone()
        if row is None:
            return None
        history = run_history(db, run_id)
        started = next((item for item in history if item["type"] == "started"), {})
        from run_admin import run_in_scope
        if not run_in_scope(row, started, state.repo, False):
            return None
        body = render_report(run_status(row, history))
        if len(body.encode()) > REPORT_LIMIT:
            truncated = body.encode()[: REPORT_LIMIT - 20].decode("utf-8", "ignore")
            body = truncated + "\n\ntruncated\n"
        return body


def config_payload(repo):
    from tui_settings import ConfigForm
    form = ConfigForm(repo)
    digest = hashlib.sha256((form.original or b"")).hexdigest()
    fields = []
    for (table, key, _), value in zip(form.fields, form.values):
        fields.append({"table": table, "key": key, "value": value})
    return {"path": str(form.path), "revision": digest, "fields": fields}


def save_config_payload(repo, revision, values):
    from tui_settings import ConfigForm
    form = ConfigForm(repo)
    digest = hashlib.sha256((form.original or b"")).hexdigest()
    if digest != revision:
        raise ValueError("revision_conflict")
    if not isinstance(values, list) or len(values) != len(form.values):
        raise ValueError("bad_request")
    for index, value in enumerate(values):
        if not isinstance(value, str):
            raise ValueError("bad_request")
        form.values[index] = value
    path = form.save()
    return {"path": str(path), "revision": hashlib.sha256(path.read_bytes()).hexdigest()}


def read_launch_log(path, limit=LAUNCH_LOG_LIMIT):
    with Path(path).open(encoding="utf-8", errors="replace") as handle:
        return handle.read(limit)


class ServeHTTPServer(ThreadingHTTPServer):
    """Threading server that keeps peer disconnects off stderr (TUI-safe)."""

    def handle_error(self, request, client_address):
        if is_client_disconnect(sys.exc_info()[1]):
            return
        super().handle_error(request, client_address)


class Handler(BaseHTTPRequestHandler):
    server_version = "atb-serve/1"
    protocol_version = "HTTP/1.1"

    @property
    def state(self):
        return self.server.atb_state

    def handle(self):
        try:
            super().handle()
        except Exception as error:
            if is_client_disconnect(error):
                return
            raise

    def log_message(self, fmt, *args):
        # Avoid logging secrets; keep method/path/status only via safe helper.
        return

    def _log(self, status):
        log.info("%s %s %s", self.command, urlparse(self.path).path, status)

    def _send(self, status, body=b"", content_type="application/json; charset=utf-8",
              headers=None, cache=False):
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store" if not cache else "public, max-age=60")
        for key, value in (headers or {}).items():
            self.send_header(key, value)
        self.end_headers()
        if body and self.command != "HEAD":
            self.wfile.write(body)
        self._log(status)

    def _json_error(self, status, code, message):
        payload = json.dumps({"error": {"code": code, "message": message}}).encode()
        self._send(status, payload)

    def _read_json(self):
        length = self.headers.get("Content-Length")
        if length is None:
            raise ValueError("bad_request")
        try:
            size = int(length)
        except ValueError as error:
            raise ValueError("bad_request") from error
        if size < 0 or size > BODY_LIMIT:
            raise ValueError("payload_too_large")
        raw = self.rfile.read(size)
        if self.headers.get("Content-Type", "").split(";")[0].strip() != "application/json":
            raise ValueError("bad_request")
        try:
            value = json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as error:
            raise ValueError("bad_request") from error
        if not isinstance(value, dict):
            raise ValueError("bad_request")
        return value

    def _check_host(self):
        host = self.headers.get("Host", "")
        return host == self.state.host_header

    def _session_cookie(self):
        cookie = SimpleCookie(self.headers.get("Cookie", ""))
        morsel = cookie.get("atb_session")
        return morsel.value if morsel else None

    def _require_session(self):
        if not self.state.check_session(self._session_cookie()):
            self._json_error(401, "unauthorized", "Authentication required")
            return False
        return True

    def _require_mutation_guards(self):
        origin = self.headers.get("Origin")
        if origin != self.state.origin:
            self._json_error(403, "forbidden", "Invalid origin")
            return False
        if self.headers.get("X-ATB-Request") != REQUEST_HEADER:
            self._json_error(403, "forbidden", "Missing request header")
            return False
        return True

    def do_GET(self):
        if not self._check_host():
            self._json_error(403, "forbidden", "Invalid host")
            return
        parsed = urlparse(self.path)
        path = parsed.path
        query = parse_qs(parsed.query)

        if path.startswith("/api/"):
            if "code" in query:
                self._json_error(400, "bad_request", "Do not pass secrets in the query string")
                return
            if not self._require_session():
                return
            if path == "/api/v1/snapshot":
                return self._snapshot(query)
            if path == "/api/v1/runs":
                return self._runs(query)
            if path.startswith("/api/v1/runs/") and path.endswith("/report"):
                run_id = path[len("/api/v1/runs/"):-len("/report")]
                return self._report(run_id)
            if path.startswith("/api/v1/runs/"):
                run_id = path[len("/api/v1/runs/"):]
                if "/" in run_id:
                    self._json_error(404, "not_found", "Unknown route")
                    return
                return self._run_detail(run_id)
            if path == "/api/v1/events":
                return self._events(query)
            if path == "/api/v1/launches":
                return self._launches()
            if path.startswith("/api/v1/launches/"):
                launch_id = path[len("/api/v1/launches/"):]
                if "/" in launch_id or not re.fullmatch(r"[a-f0-9]+", launch_id):
                    self._json_error(404, "not_found", "Unknown route")
                    return
                return self._launch_detail(launch_id)
            if path == "/api/v1/config":
                return self._config_get()
            if path == "/api/v1/meta":
                return self._meta()
            self._json_error(404, "not_found", "Unknown route")
            return

        return self._static(path)

    def do_POST(self):
        if not self._check_host():
            self._json_error(403, "forbidden", "Invalid host")
            return
        parsed = urlparse(self.path)
        path = parsed.path
        query = parse_qs(parsed.query)
        if "code" in query:
            self._json_error(400, "bad_request", "Do not pass secrets in the query string")
            return
        if path == "/api/v1/session":
            if not self._require_mutation_guards():
                return
            return self._session()
        if path.startswith("/api/v1/runs/") and path.endswith("/actions"):
            if not self._require_session() or not self._require_mutation_guards():
                return
            run_id = path[len("/api/v1/runs/"):-len("/actions")]
            return self._actions(run_id)
        if path.startswith("/api/v1/runs/") and path.endswith("/worker"):
            if not self._require_session() or not self._require_mutation_guards():
                return
            run_id = path[len("/api/v1/runs/"):-len("/worker")]
            return self._worker(run_id)
        if path == "/api/v1/tasks":
            if not self._require_session() or not self._require_mutation_guards():
                return
            return self._tasks()
        if path == "/api/v1/config":
            if not self._require_session() or not self._require_mutation_guards():
                return
            return self._config_post()
        self._json_error(404, "not_found", "Unknown route")

    def _session(self):
        try:
            body = self._read_json()
        except ValueError as error:
            code = str(error)
            status = 413 if code == "payload_too_large" else 400
            self._json_error(status, code, "Invalid session request")
            return
        if not self.state.consume_code(body.get("code")):
            self._json_error(401, "unauthorized", "Invalid or used code")
            return
        cookie = f"atb_session={self.state.session_token}; HttpOnly; SameSite=Strict; Path=/"
        payload = json.dumps({"ok": True}).encode()
        self._send(200, payload, headers={"Set-Cookie": cookie})

    def _snapshot(self, query):
        view = (query.get("view") or ["visible"])[0]
        if view not in VIEWS:
            self._json_error(400, "bad_request", "Invalid view")
            return
        q = (query.get("q") or [""])[0]
        expected_gen = (query.get("generation") or [None])[0]
        payload = build_snapshot(self.state, view, q)
        if expected_gen and expected_gen != payload["generation"]:
            self._send(200, json.dumps({"reset": True, "generation": payload["generation"]}).encode())
            return
        self._send(200, json.dumps(payload).encode())

    def _runs(self, query):
        view = (query.get("view") or ["visible"])[0]
        if view not in VIEWS:
            self._json_error(400, "bad_request", "Invalid view")
            return
        q = (query.get("q") or [""])[0]
        try:
            limit = int((query.get("limit") or ["50"])[0])
        except ValueError:
            self._json_error(400, "bad_request", "Invalid limit")
            return
        if not 1 <= limit <= 100:
            self._json_error(400, "bad_request", "Invalid limit")
            return
        before = None
        if "before" in query:
            try:
                before = int(query["before"][0])
            except ValueError:
                self._json_error(400, "bad_request", "Invalid before cursor")
                return
        payload = build_run_page(self.state, view, q, limit, before)
        self._send(200, json.dumps(payload).encode())

    def _run_detail(self, run_id):
        detail = build_run_detail(self.state, run_id)
        if detail is None:
            self._json_error(404, "not_found", "Run not found")
            return
        self._send(200, json.dumps(detail).encode())

    def _report(self, run_id):
        body = build_report(self.state, run_id)
        if body is None:
            self._json_error(404, "not_found", "Run not found")
            return
        self._send(200, body.encode(), content_type="text/markdown; charset=utf-8")

    def _meta(self):
        from recipes import RECIPES
        from skill_config import read_config
        from workflow import HARNESSES
        config = {}
        path = self.state.repo / "atb.toml"
        if path.exists():
            try:
                config = read_config(path)
            except (OSError, ValueError):
                config = {}
        custom = config.get("workflows", {}) if isinstance(config.get("workflows", {}), dict) else {}
        workflows = list(dict.fromkeys((*RECIPES, *custom)))
        self._send(200, json.dumps({
            "repo": str(self.state.repo),
            "workflows": workflows,
            "harnesses": list(HARNESSES),
            "posix_controls": os.name == "posix",
        }).encode())

    def _launches(self):
        self.state.sync_managed()
        items = []
        with self.state.worker_lock:
            for launch_id, info in self.state.launches.items():
                process = info["process"]
                items.append({
                    "id": launch_id,
                    "run_id": info.get("run_id"),
                    "alive": process.poll() is None,
                    "exit_code": process.poll(),
                })
        self._send(200, json.dumps({"launches": items}).encode())

    def _launch_detail(self, launch_id):
        self.state.sync_managed()
        with self.state.worker_lock:
            info = self.state.launches.get(launch_id)
            if info is None:
                self._json_error(404, "not_found", "Launch not found")
                return
            process = info["process"]
            path = info["path"]
            run_id = info.get("run_id")
        try:
            body = read_launch_log(path)
        except OSError:
            self._json_error(404, "not_found", "Launch log unavailable")
            return
        payload = {
            "id": launch_id,
            "run_id": run_id,
            "alive": process.poll() is None,
            "exit_code": process.poll(),
            "body": body,
        }
        self._send(200, json.dumps(payload).encode())

    def _config_get(self):
        try:
            payload = config_payload(self.state.repo)
        except (OSError, ValueError) as error:
            self._json_error(400, "bad_request", str(error))
            return
        self._send(200, json.dumps(payload).encode())

    def _config_post(self):
        try:
            body = self._read_json()
        except ValueError as error:
            code = str(error)
            status = 413 if code == "payload_too_large" else 400
            self._json_error(status, code, "Invalid config body")
            return
        revision = body.get("revision")
        values = body.get("values")
        if not isinstance(revision, str):
            self._json_error(400, "bad_request", "revision required")
            return
        try:
            result = save_config_payload(self.state.repo, revision, values)
        except ValueError as error:
            code = str(error)
            if code == "revision_conflict":
                self._json_error(409, code, "atb.toml changed while editing")
                return
            self._json_error(400, "bad_request", str(error))
            return
        except OSError as error:
            self._json_error(400, "bad_request", str(error))
            return
        self._send(200, json.dumps(result).encode())

    def _tasks(self):
        try:
            body = self._read_json()
        except ValueError as error:
            code = str(error)
            status = 413 if code == "payload_too_large" else 400
            self._json_error(status, code, "Invalid task body")
            return
        request = body.get("request")
        workflow = body.get("workflow") or "sdlc"
        check = body.get("check") or ""
        harness = body.get("harness") or ""
        if not isinstance(request, str) or not request.strip():
            self._json_error(400, "bad_request", "request required")
            return
        for value in (workflow, check, harness):
            if not isinstance(value, str):
                self._json_error(400, "bad_request", "invalid task fields")
                return
        from tui_tasks import launch_task
        try:
            process, path = launch_task(self.state.home, str(self.state.repo), request, workflow, check, harness)
        except ValueError as error:
            self._json_error(400, "bad_request", str(error))
            return
        except OSError as error:
            self._json_error(400, "bad_request", str(error))
            return
        launch_id = self.state.register_launch(process, path)
        self._send(200, json.dumps({"id": launch_id, "run_id": None}).encode())

    def _worker(self, run_id):
        try:
            body = self._read_json()
        except ValueError as error:
            code = str(error)
            status = 413 if code == "payload_too_large" else 400
            self._json_error(status, code, "Invalid worker body")
            return
        action = body.get("action")
        if action not in WORKER_ACTIONS:
            self._json_error(400, "bad_request", "action required")
            return
        detail = build_run_detail(self.state, run_id)
        if detail is None:
            self._json_error(404, "not_found", "Run not found")
            return
        if action == "resume":
            if detail["worker"] is not None:
                self._json_error(409, "conflict", "Worker already running")
                return
            if not detail["resumable"]:
                self._json_error(409, "conflict", "Run is not resumable")
                return
            from tui_tasks import launch_worker
            try:
                process, path = launch_worker(self.state.home, ["resume", run_id], self.state.repo)
            except (OSError, ValueError) as error:
                self._json_error(400, "bad_request", str(error))
                return
            launch_id = self.state.register_launch(process, path)
            with self.state.worker_lock:
                self.state.managed[run_id] = process
                self.state.launches[launch_id]["run_id"] = run_id
            self._send(200, json.dumps({"ok": True, "worker": "running", "launch_id": launch_id}).encode())
            return

        self.state.sync_managed()
        with self.state.worker_lock:
            process = self.state.managed.get(run_id)
        if process is None or process.poll() is not None:
            self._json_error(409, "conflict", "No managed worker for this run")
            return
        if os.name != "posix":
            self._json_error(400, "unsupported", "Process controls require macOS or Linux")
            return
        from tui_tasks import signal_worker
        try:
            if action == "pause":
                signal_worker(process, "pause")
                with self.state.worker_lock:
                    self.state.paused.add(process)
                status = "paused"
            elif action == "continue":
                signal_worker(process, "continue")
                with self.state.worker_lock:
                    self.state.paused.discard(process)
                status = "running"
            else:
                with self.state.worker_lock:
                    if process in self.state.paused:
                        signal_worker(process, "continue")
                        self.state.paused.discard(process)
                    signal_worker(process, "stop")
                    self.state.stopping_workers.add(process)
                status = "stopping"
        except ValueError as error:
            self._json_error(409, "conflict", str(error))
            return
        except OSError as error:
            self._json_error(400, "bad_request", str(error))
            return
        self._send(200, json.dumps({"ok": True, "worker": status}).encode())

    def _actions(self, run_id):
        try:
            body = self._read_json()
        except ValueError as error:
            code = str(error)
            status = 413 if code == "payload_too_large" else 400
            self._json_error(status, code, "Invalid action body")
            return
        action = body.get("action")
        revision = body.get("expected_revision")
        if action not in ("archive", "trash", "restore") or not isinstance(revision, int):
            self._json_error(400, "bad_request", "action and expected_revision required")
            return
        detail = build_run_detail(self.state, run_id)
        if detail is None:
            self._json_error(404, "not_found", "Run not found")
            return
        try:
            with closing(open_db(self.state.home, writable=True)) as db:
                ensure_run_admin_schema(db)
                result = apply_visibility(db, run_id, action, expected_revision=revision)
        except ValueError as error:
            code = str(error)
            status = 409 if code in ("revision_conflict", "not_archivable", "invalid_transition") else 400
            if code == "unknown_run":
                status, code = 404, "not_found"
            self._json_error(status, code, code.replace("_", " "))
            return
        self._send(200, json.dumps(result).encode())

    def _events(self, query):
        last_event = self.headers.get("Last-Event-ID")
        after_raw = last_event if last_event not in (None, "") else (query.get("after") or ["0"])[0]
        try:
            after = int(after_raw)
        except ValueError:
            self._json_error(400, "bad_request", "Invalid after cursor")
            return
        expected_gen = (query.get("generation") or [None])[0]
        with self.state.sse_lock:
            if self.state.sse_count >= SSE_LIMIT:
                self._json_error(429, "rate_limited", "Too many SSE connections")
                return
            self.state.sse_count += 1
        try:
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Accel-Buffering", "no")
            self.send_header("Connection", "keep-alive")
            self.end_headers()
            self._log(200)
            self._stream_events(after, expected_gen)
        except Exception as error:
            if not is_client_disconnect(error):
                raise
        finally:
            with self.state.sse_lock:
                self.state.sse_count -= 1

    def _stream_events(self, after, expected_gen):
        last_ping = time.monotonic()
        cursor = after
        while not self.state.stopping.is_set():
            with closing(open_db(self.state.home)) as db:
                gen = generation(db)
                if expected_gen and gen != expected_gen:
                    self._write_sse("reset", {}, event_id=None)
                    return
                max_id = db.execute("SELECT MAX(id) FROM events").fetchone()[0] or 0
                if cursor > max_id:
                    self._write_sse("reset", {}, event_id=None)
                    return
                if max_id - cursor > SSE_REPLAY_MAX:
                    self._write_sse("reset", {}, event_id=None)
                    return
                allowed = scoped_ids(db, self.state.repo)
                rows = db.execute(
                    "SELECT id, task, kind FROM events WHERE id>? ORDER BY id LIMIT 100",
                    (cursor,)).fetchall()
            batch = []
            for row in rows:
                cursor = row["id"]
                if row["task"] in allowed and row["kind"] in STREAM_KINDS:
                    batch.append((row["id"], row["task"], row["kind"]))
            if batch:
                for event_id, task, kind in batch:
                    self._write_sse("run.changed", {"run_id": task, "kind": kind}, event_id=event_id)
                last_ping = time.monotonic()
            elif time.monotonic() - last_ping >= SSE_HEARTBEAT:
                self.wfile.write(b": ping\n\n")
                self.wfile.flush()
                last_ping = time.monotonic()
            if self.state.stopping.wait(SSE_POLL):
                break

    def _write_sse(self, event, data, event_id=None):
        lines = []
        if event_id is not None:
            lines.append(f"id: {event_id}")
        lines.append(f"event: {event}")
        lines.append(f"data: {json.dumps(data, separators=(',', ':'))}")
        lines.append("")
        self.wfile.write(("\n".join(lines) + "\n").encode())
        self.wfile.flush()

    def _static(self, path):
        if path in ("", "/"):
            path = "/index.html"
        if ".." in path or path.startswith("/api/"):
            self._json_error(404, "not_found", "Not found")
            return
        relative = path.lstrip("/")
        target = (self.state.web_root / relative).resolve()
        try:
            target.relative_to(self.state.web_root.resolve())
        except ValueError:
            self._json_error(404, "not_found", "Not found")
            return
        if not target.is_file():
            self.send_response(404)
            self.send_header("Content-Type", "text/plain; charset=utf-8")
            body = b"Not found"
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            self._log(404)
            return
        suffix = target.suffix.lower()
        types = {".html": "text/html; charset=utf-8", ".js": "text/javascript; charset=utf-8",
                 ".css": "text/css; charset=utf-8", ".svg": "image/svg+xml"}
        body = target.read_bytes()
        self._send(200, body, content_type=types.get(suffix, "application/octet-stream"), cache=True)


def prepare_home(home):
    with closing(open_db(home, writable=True)) as db:
        db.executescript("""
            CREATE TABLE IF NOT EXISTS runs(id TEXT PRIMARY KEY, request TEXT, criteria TEXT,
                repo TEXT, baseline TEXT, command TEXT, new_project INTEGER, phase TEXT, turn INTEGER);
            CREATE TABLE IF NOT EXISTS events(id INTEGER PRIMARY KEY, task TEXT, kind TEXT,
                timestamp TEXT DEFAULT CURRENT_TIMESTAMP, data TEXT);
            CREATE INDEX IF NOT EXISTS task_events ON events(task,id);
            CREATE TABLE IF NOT EXISTS logs(id INTEGER PRIMARY KEY, task TEXT, body TEXT);
        """)
        ensure_run_admin_schema(db)


def create_server(home, repo, port):
    repo = Path(repo).resolve()
    if not repo.is_dir():
        raise ValueError(f"Not a directory: {repo}")
    prepare_home(home)
    state = ServeState(home, repo, port)
    server = ServeHTTPServer((HOST, port), Handler)
    server.atb_state = state
    server.daemon_threads = True
    return server, state


def serve(home, args):
    logging.basicConfig(level=logging.INFO, format="atb serve: %(message)s")
    port = args.port
    repo = (args.repo or Path.cwd()).resolve()
    server, state = create_server(home, repo, port)

    def stop(signum=None, frame=None):
        state.stopping.set()
        threading.Thread(target=server.shutdown, daemon=True).start()

    previous_int = signal.signal(signal.SIGINT, stop)
    previous_term = signal.signal(signal.SIGTERM, stop)
    print_access_banner(repo, state.origin, state.bootstrap_code, port)
    try:
        server.serve_forever(poll_interval=0.5)
    finally:
        signal.signal(signal.SIGINT, previous_int)
        signal.signal(signal.SIGTERM, previous_term)
        server.server_close()
    return 0
