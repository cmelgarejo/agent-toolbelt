"""Publish Toolbelt run status to Agent Virtual Office."""

from contextlib import closing
from http.client import HTTPException
import json
import os
from pathlib import Path
import sqlite3
import sys
import time
from urllib.error import HTTPError
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener


PHASE_ROLES = {
    "prompt": "pm",
    "explore": "res",
    "plan": "arch",
    "design": "arch",
    "implement": "dev",
    "test": "qa",
    "quality": "qa",
    "review": "gate",
    "verify": "gate",
    "document": "res",
    "pr": "pm",
}
POLL_SECONDS = 1
HEARTBEAT_SECONDS = 30


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *_args, **_kwargs):
        return None


def office_origin(url):
    origin = urlsplit(url)
    if (origin.scheme not in ("http", "https") or not origin.hostname or origin.username is not None
            or origin.path not in ("", "/") or origin.query or origin.fragment):
        raise ValueError("--office must be an HTTP or HTTPS origin, such as http://localhost:5174")
    return f"{origin.scheme}://{origin.netloc}"


def post(opener, origin, path, payload, token):
    headers = {"Content-Type": "application/json"}
    if token:
        headers["X-Office-Token"] = token
    request = Request(origin + path, data=json.dumps(payload).encode("utf-8"), headers=headers)
    with opener.open(request, timeout=3):
        pass


def apply_event(states, kind, data):
    phase = data.get("phase")
    state = None
    if kind == "verified":
        passed = (data["exit_code"] == 0 and data["verdict"] == "pass"
                  and data["before"] == data["after"])
        phase, state = "verify", "done" if passed else "blocked"
    elif kind == "pr_published":
        phase, state = "pr", "done"
    elif kind == "checked" and data.get("check") == "test":
        phase, state = "test", "done" if data["passed"] else "blocked"
    elif phase in PHASE_ROLES:
        if kind == "attempt_started":
            state = "planning" if phase == "plan" else "working"
        elif kind == "handoff":
            state = "blocked" if data.get("details", {}).get("verdict") == "repair" else "done"
        elif kind == "approval_requested":
            state = "approval"
        elif kind == "approval_granted":
            state = "done"
        elif kind == "attempt_finished" and states.get(phase) != "approval":
            state = "done" if data["outcome"] == "accepted" else "blocked"
        elif kind == "phase_finished":
            state = "done" if data["passed"] else "blocked"
    if state is not None:
        states.pop(phase, None)
        states[phase] = state


def office_status(run_id, phase, states):
    # A role can represent several stages. The current phase is displayed last.
    agents = {role: {"role": role, "status": "idle", "task": ""}
              for role in dict.fromkeys((*PHASE_ROLES.values(), "ops"))}
    displayed = dict(states)
    if phase in PHASE_ROLES:
        state = displayed.pop(phase, "idle")
        displayed[phase] = "idle" if state == "done" else state
    for stage, state in displayed.items():
        role = PHASE_ROLES[stage]
        agents[role] = {"role": role, "task": stage, "status": state}
        if state == "approval":
            agents[role].update(status="blocked", label="Waiting for human approval")
        elif stage == "pr" and state == "done":
            agents[role]["label"] = "Draft PR opened"
        elif stage == "document" and state == "done":
            agents[role]["label"] = "Documentation ready"
        elif stage == "test" and state in ("done", "blocked"):
            agents[role]["label"] = "Tests passed" if state == "done" else "Tests failed"
    return {"type": "office-status", "workflow": f"atb {run_id} / {phase}",
            "agents": list(agents.values())}


def read_updates(db, run_id, after):
    with db:
        db.execute("BEGIN")
        row = db.execute("SELECT phase FROM runs WHERE id=?", (run_id,)).fetchone()
        if row is None:
            raise ValueError(f"Unknown run {run_id}")
        events = db.execute("""
            SELECT id, kind, data FROM events WHERE task=? AND id>? ORDER BY id
        """, (run_id, after)).fetchall()
    return row[0], events


def watch_office(home, args):
    origin = office_origin(args.office)
    database = Path(home) / "runs.db"
    if not database.is_file():
        raise ValueError(f"No runs database at {database}. Use the same TOOLBELT_HOME as the run.")

    opener = build_opener(NoRedirect())
    token = os.environ.get("OFFICE_API_TOKEN")
    states = {}
    cursor, last_sent = 0, None
    last_sent_at = 0.0
    last_error = None
    with closing(sqlite3.connect(database.as_uri() + "?mode=ro", uri=True)) as db:
        while True:
            phase, updates = read_updates(db, args.id, cursor)
            for cursor, kind, raw in updates:
                apply_event(states, kind, json.loads(raw))
            payload = office_status(args.id, phase, states)
            now = time.monotonic()
            try:
                if payload != last_sent or now - last_sent_at >= HEARTBEAT_SECONDS:
                    post(opener, origin, "/api/status", payload, token)
                    if payload != last_sent or last_error:
                        print(f"atb: {args.id} / {phase} → {origin}", file=sys.stderr, flush=True)
                    last_sent, last_sent_at = payload, now
                last_error = None
            except (OSError, HTTPException) as error:
                if args.once or (isinstance(error, HTTPError) and error.code < 500):
                    raise ValueError(f"Agent Virtual Office: {error}") from error
                last_sent = None
                message = str(error)
                if message != last_error:
                    print(f"atb: Agent Virtual Office unavailable, retrying: {message}",
                          file=sys.stderr, flush=True)
                    last_error = message
            if args.once:
                return 0
            time.sleep(POLL_SECONDS)
