"""Shared run listing and visibility rules for CLI, TUI, and the HTTP server."""

from datetime import datetime, timezone
import json
from pathlib import Path

TERMINAL_PHASES = frozenset(("completed", "abandoned"))
VIEWS = ("visible", "active", "finished", "archived", "trashed")
VISIBILITIES = ("visible", "archived", "trashed")
ACTIONS = ("archive", "trash", "restore")

# archive / trash / restore → required current visibility → next visibility
TRANSITIONS = {
    "archive": ("visible", "archived"),
    "trash": ("archived", "trashed"),
    "restore": {
        "archived": "visible",
        "trashed": "archived",
    },
}


def utc_now():
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _columns(db, table):
    return {row[1] for row in db.execute(f"PRAGMA table_info({table})")}


def ensure_run_admin_schema(db):
    columns = _columns(db, "runs")
    if "visibility" not in columns:
        db.execute("ALTER TABLE runs ADD COLUMN visibility TEXT NOT NULL DEFAULT 'visible'")
    if "visibility_at" not in columns:
        db.execute("ALTER TABLE runs ADD COLUMN visibility_at TEXT")
    if "revision" not in columns:
        db.execute("ALTER TABLE runs ADD COLUMN revision INTEGER NOT NULL DEFAULT 0")
    db.execute("""
        CREATE TABLE IF NOT EXISTS atb_meta(
            key TEXT PRIMARY KEY, value TEXT NOT NULL)
    """)
    row = db.execute("SELECT value FROM atb_meta WHERE key='generation'").fetchone()
    if row is None:
        import uuid
        db.execute("INSERT INTO atb_meta(key, value) VALUES('generation', ?)",
                   (uuid.uuid4().hex,))
    db.commit()


def generation(db):
    row = db.execute("SELECT value FROM atb_meta WHERE key='generation'").fetchone()
    if row is None:
        return None
    return row[0] if not hasattr(row, "keys") else row["value"]


def pending_approval(history):
    latest = next((entry for entry in reversed(history)
                   if entry["type"] in ("approval_requested", "approval_granted")), None)
    if latest and latest["type"] == "approval_requested":
        return {key: latest[key] for key in ("phase", "attempt", "log", "next")}
    return None


def open_attempt(history):
    latest = next((entry for entry in reversed(history)
                   if entry["type"] in ("attempt_started", "attempt_finished")), None)
    return latest is not None and latest["type"] == "attempt_started"


def archivable(phase, history):
    if phase not in TERMINAL_PHASES:
        return False
    if pending_approval(history):
        return False
    if open_attempt(history):
        return False
    return True


def run_in_scope(row, started_data, repo, include_all):
    if include_all:
        return True
    repo = Path(repo).resolve()
    checkout = Path(row["repo"]).resolve()
    worktree = started_data.get("worktree")
    source = Path(worktree["source"]).resolve() if worktree else checkout
    return (repo.is_relative_to(source) or repo.is_relative_to(checkout)
            or checkout.is_relative_to(repo))


def _matches_view(visibility, phase, view):
    if view == "visible":
        return visibility == "visible"
    if view == "active":
        return visibility == "visible" and phase not in TERMINAL_PHASES
    if view == "finished":
        return visibility == "visible" and phase in TERMINAL_PHASES
    if view == "archived":
        return visibility == "archived"
    if view == "trashed":
        return visibility == "trashed"
    raise ValueError(f"Unknown view {view}")


def _matches_query(run_id, request, query):
    if not query:
        return True
    needle = query.casefold()
    return needle in run_id.casefold() or needle in request.casefold()


def find_runs(db, repo, include_all, view="visible", query=""):
    if view not in VIEWS:
        raise ValueError(f"Unknown view {view}")
    rows = db.execute("""
        SELECT runs.id, runs.request, runs.repo, runs.phase, runs.visibility, runs.revision,
               events.id AS started_id, events.data, events.timestamp
        FROM runs JOIN events ON events.task = runs.id AND events.kind = 'started'
        ORDER BY events.id DESC
    """)
    for row in rows:
        started = json.loads(row["data"])
        if not run_in_scope(row, started, repo, include_all):
            continue
        visibility = row["visibility"] if row["visibility"] is not None else "visible"
        revision = int(row["revision"] or 0)
        if not _matches_view(visibility, row["phase"], view):
            continue
        request = " ".join(row["request"].split())
        if not _matches_query(row["id"], request, query):
            continue
        name = started.get("recipe", {}).get("name", "legacy")
        yield dict(id=row["id"], phase=row["phase"], timestamp=row["timestamp"],
                   workflow=name, request=request, visibility=visibility, revision=revision,
                   started_id=row["started_id"])


def run_history(db, task):
    rows = db.execute("SELECT * FROM events WHERE task=? ORDER BY id", (task,))
    return [dict(id=row["id"], type=row["kind"], timestamp=row["timestamp"], **json.loads(row["data"]))
            for row in rows]


def _target_visibility(action, current):
    rule = TRANSITIONS[action]
    if action == "restore":
        if current not in rule:
            raise ValueError("invalid_transition")
        return rule[current]
    expected, destination = rule
    if current != expected:
        raise ValueError("invalid_transition")
    return destination


def apply_visibility(db, run_id, action, expected_revision=None):
    if action not in ACTIONS:
        raise ValueError(f"Unknown action {action}")
    db.execute("BEGIN IMMEDIATE")
    try:
        row = db.execute("SELECT id, phase, visibility, revision FROM runs WHERE id=?",
                         (run_id,)).fetchone()
        if row is None:
            raise ValueError("unknown_run")
        current = row["visibility"] if row["visibility"] is not None else "visible"
        revision = int(row["revision"] or 0)
        if expected_revision is not None and expected_revision != revision:
            raise ValueError("revision_conflict")

        # Already-applied actions succeed without a new event.
        if action == "archive" and current == "archived":
            db.execute("COMMIT")
            return dict(id=run_id, visibility=current, revision=revision, changed=False)
        if action == "trash" and current == "trashed":
            db.execute("COMMIT")
            return dict(id=run_id, visibility=current, revision=revision, changed=False)
        if action == "restore" and current == "visible":
            db.execute("COMMIT")
            return dict(id=run_id, visibility=current, revision=revision, changed=False)

        destination = _target_visibility(action, current)
        if action == "archive":
            history = run_history(db, run_id)
            if not archivable(row["phase"], history):
                raise ValueError("not_archivable")

        at = utc_now()
        new_revision = revision + 1
        db.execute("UPDATE runs SET visibility=?, visibility_at=?, revision=? WHERE id=?",
                   (destination, at, new_revision, run_id))
        db.execute("INSERT INTO events(task,kind,data) VALUES(?,?,?)",
                   (run_id, "visibility_changed",
                    json.dumps({"from": current, "to": destination, "at": at})))
        db.execute("COMMIT")
        return dict(id=run_id, visibility=destination, revision=new_revision, changed=True)
    except Exception:
        try:
            db.execute("ROLLBACK")
        except Exception:
            pass
        raise


def valid_actions(visibility, phase, history):
    actions = []
    if visibility == "visible" and archivable(phase, history):
        actions.append("archive")
    elif visibility == "archived":
        actions.extend(["restore", "trash"])
    elif visibility == "trashed":
        actions.append("restore")
    return actions
