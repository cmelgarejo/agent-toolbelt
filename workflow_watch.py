"""Publish a local, versioned projection of a Toolbelt run for local visualizers."""

from __future__ import annotations

from contextlib import closing
from dataclasses import dataclass
import json
import os
from pathlib import Path
import re
import sqlite3
import sys
import tempfile
import time

from office_watch import POLL_SECONDS, read_updates


@dataclass
class RunProjection:
    active: tuple[str, str] | None = None
    blocked: bool = False
    test: str | None = None
    draft_pr: bool = False
    awaiting_approval: bool = False

    def apply(self, kind, data):
        phase = data.get("phase")
        if kind == "attempt_started":
            self.active = phase, data.get("invocation", data.get("attempt"))
            self.blocked = False
        elif kind == "attempt_finished":
            if self.active == (phase, data.get("invocation", data.get("attempt"))):
                self.active = None
                self.blocked = data["outcome"] != "accepted"
        elif kind == "handoff":
            self.blocked = data.get("details", {}).get("verdict") == "repair"
        elif kind == "phase_finished":
            self.blocked = not data["passed"]
            if phase == "test":
                self.test = "pass" if data["passed"] else "fail"
        elif kind == "verified":
            checked = data["exit_code"] == 0 and data["before"] == data["after"]
            self.blocked = not (checked and data["verdict"] == "pass")
            self.test = "pass" if checked else "fail"
        elif kind == "approval_requested":
            self.awaiting_approval = True
        elif kind == "approval_granted":
            self.awaiting_approval = False
        elif kind == "pr_published":
            self.draft_pr = True

    def snapshot(self, run, phase):
        status = "pending"
        if phase == "completed":
            status = "completed"
        elif self.awaiting_approval:
            status = "blocked"
        elif self.active and self.active[0] == phase:
            status = "running"
        elif self.blocked:
            status = "blocked"
        return dict(schema_version=1, run=run, phase=phase, status=status,
                    test=self.test, draft_pr=self.draft_pr)


def write_snapshot(path, payload):
    # The visualizer can scan the directory at any point in the write.
    stream = tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent,
                                         prefix=".atb-", delete=False)
    temporary = Path(stream.name)
    try:
        with stream:
            json.dump(payload, stream, separators=(",", ":"))
            stream.write("\n")
        temporary.replace(path)
    finally:
        temporary.unlink(missing_ok=True)


def watch_snapshot(home, args, directory):
    if not re.fullmatch(r"[0-9a-f]{32}", args.id):
        raise ValueError("Expected a 32-character Toolbelt run ID")
    database = home / "runs.db"
    if not database.is_file():
        raise ValueError(f"No runs database at {database}. Use the same TOOLBELT_HOME as the run.")

    path = directory.expanduser().resolve() / f"{args.id}.json"
    projection = RunProjection()
    cursor, last_sent = 0, None
    with closing(sqlite3.connect(database.as_uri() + "?mode=ro", uri=True)) as db:
        while True:
            phase, updates = read_updates(db, args.id, cursor)
            for cursor, kind, raw in updates:
                projection.apply(kind, json.loads(raw))
            payload = projection.snapshot(args.id, phase)
            if payload != last_sent or not path.exists():
                path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
                write_snapshot(path, payload)
                print(f"atb: {args.id} / {phase} ({payload['status']}) → {path}",
                      file=sys.stderr, flush=True)
                last_sent = payload
            if args.once:
                return 0
            time.sleep(POLL_SECONDS)
