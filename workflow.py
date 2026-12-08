"""Durable manual handoffs and an independent command gate."""
import argparse
from contextlib import ExitStack, closing, redirect_stdout
import io
import tempfile
import hashlib
import json
import os
import sqlite3
import stat
import subprocess
import sys
import time
import uuid
from pathlib import Path

from external_process import run_external
from diagnostics import compact_diagnostic, run_doctor
from agent_events import ROLE_BY_PHASE, project_agents
from factory_runtime import add_cli as add_factory_cli, dispatch_factory, ensure_factory_schema
from reporting import PR_FIELDS, render_report
from terminal_ui import run_tui
from tui_presentation import THEMES
from tui_i18n import LANGUAGES
from publication import run_pr
from pr_review import run_pr_review
from office_watch import watch_office
from workflow_watch import watch_snapshot
from harness_metrics import pi_answer, reported_turns, token_counts
from run_worktree import isolated_checkout
from recipes import AGENT_PHASES, COMMAND_PHASES, QUALITY_CHECKS, RECIPES, resolve_recipe
from skill_config import load_phase_skills, read_config
from run_admin import (VIEWS, apply_visibility, ensure_run_admin_schema,
                       find_runs as admin_find_runs, run_history as admin_run_history)


APPROVAL_REQUIRED = 3
APPROVABLE_PHASES = ("plan", "design")


HARNESSES = ("codex", "pi", "claude", "opencode", "gemini", "agy", "grok")


def snapshot(repo):
    def git(*args, check=True):
        return run_external(["git", *args], cwd=repo, capture_output=True, check=check)
    head = git("rev-parse", "--verify", "HEAD", check=False).stdout.decode().strip()
    if git("rev-parse", "--show-toplevel", check=False).returncode == 0:
        paths = git("ls-files", "--cached", "--others", "--exclude-standard", "-z").stdout
        files = sorted(set(os.fsdecode(p) for p in paths.split(b"\0") if p))
    else:
        files = sorted(str(p.relative_to(repo)) for p in repo.rglob("*")
                       if p.is_symlink() or p.is_file())
    digest = hashlib.sha256()
    for name in files:
        path = repo / name
        try:
            mode = path.lstat().st_mode
        except FileNotFoundError:
            continue
        content = hashlib.sha256()
        if stat.S_ISLNK(mode):
            content.update(os.fsencode(os.readlink(path)))
        elif stat.S_ISREG(mode):
            with path.open("rb") as stream:
                for block in iter(lambda: stream.read(65536), b""):
                    content.update(block)
        else:
            raise ValueError(f"Unsupported project entry: {name}")
        digest.update(os.fsencode(name) + b"\0" + str(mode).encode() + b"\0" + content.digest())
    return {"revision": head or None, "tree_sha256": digest.hexdigest()}


def event(db, task, kind, **fields):
    db.execute("INSERT INTO events(task,kind,data) VALUES(?,?,?)",
               (task, kind, json.dumps(fields)))


def run(render):
    parser = argparse.ArgumentParser(prog="atb")
    commands = parser.add_subparsers(dest="action", required=True)
    start = commands.add_parser("start")
    start.add_argument("request")
    start.add_argument("--criterion", required=True, action="append")
    start.add_argument("--repo", type=Path, default=Path.cwd())
    start.add_argument("--new", action="store_true")
    start.add_argument("--check", help="Trusted project verification shell command")
    for name in ("resume", "status"):
        sub = commands.add_parser(name)
        sub.add_argument("id")
        if name == "resume":
            inputs = sub.add_mutually_exclusive_group()
            inputs.add_argument("--prompt", action="store_true", help="Print the pending agent prompt")
            inputs.add_argument("--result", type=Path)
            inputs.add_argument("--harness", choices=HARNESSES,
                                help="Run one phase and submit its structured handoff")
        else:
            view = sub.add_mutually_exclusive_group()
            view.add_argument("--events", action="store_true")
            view.add_argument("--log", type=int)
            view.add_argument("--handoff", action="store_true", help="Show compact JSON for the current phase")
            view.add_argument("--agents", action="store_true", help="Show observed work executions and agent metadata")
    approve = commands.add_parser("approve", help="Approve the pending plan or design handoff")
    approve.add_argument("id")
    approve.add_argument("--log", type=int, required=True, help="ID of the handoff you reviewed")
    report = commands.add_parser("report", help="Render a saved run as Markdown")
    report.add_argument("id")
    publication = commands.add_parser("pr", help="Preview or publish a draft GitHub PR")
    publication.add_argument("id")
    publication.add_argument("--publish", action="store_true", help="Commit, push, and open a draft PR")
    publication.add_argument("--base", default="main", help="Target branch (default: main)")
    reviewer = commands.add_parser("pr-review", help="Review a pinned GitHub PR diff")
    reviewer.add_argument("number", type=int)
    reviewer.add_argument("--repo", type=Path, default=Path.cwd(), help="Checkout with the GitHub origin")
    reviewer.add_argument("--harness", choices=HARNESSES, help="Reviewer harness")
    reviewer.add_argument("--criterion", action="append", default=[], help="Review criterion (repeatable)")
    watch = commands.add_parser("watch", help="Send run status to a visualizer")
    watch.add_argument("id")
    destination = watch.add_mutually_exclusive_group()
    destination.add_argument("--office", default="http://localhost:5174",
                             help="Agent Virtual Office origin (default: %(default)s)")
    destination.add_argument("--pixtuoid", type=Path, metavar="DIR",
                             help="Write local status snapshots for Pixtuoid")
    destination.add_argument("--pixel-agents", type=Path, metavar="DIR",
                             help="Write local status snapshots for Pixel Agents")
    watch.add_argument("--once", action="store_true", help="Send the saved status once and exit")
    listing = commands.add_parser("runs", help="List runs for a checkout")
    listing.add_argument("--view", choices=VIEWS, default="visible",
                         help="Visibility filter (default: visible)")
    listing.add_argument("--query", default="", help="Case-insensitive match on run id or request")
    terminal = commands.add_parser("tui", help="Browse saved runs in the terminal")
    terminal.add_argument("--refresh", type=float, metavar="SECONDS", help="Poll interval, 0.25–60 seconds (default: 1)")
    terminal.add_argument("--theme", choices=THEMES, help="Dashboard color theme")
    terminal.add_argument("--language", choices=(*LANGUAGES, "auto"), help="TUI language (default: system locale)")
    for command in (listing, terminal):
        scope = command.add_mutually_exclusive_group()
        scope.add_argument("--repo", type=Path, help="Target checkout (default: current checkout)")
        scope.add_argument("--all", action="store_true", help="Show runs across projects")
    for name, help_text in (
        ("archive", "Archive a completed or abandoned run"),
        ("restore", "Restore a run from archived or trash"),
        ("trash", "Move an archived run to trash"),
    ):
        action = commands.add_parser(name, help=help_text)
        action.add_argument("id")
        if name == "trash":
            action.add_argument("--yes", action="store_true",
                                help="Confirm moving the run to trash")
    server = commands.add_parser("serve", help="Serve a loopback HTTP API and web client")
    server.add_argument("--repo", type=Path, help="Target checkout (default: current checkout)")
    server.add_argument("--port", type=int, default=8765, help="Loopback port (default: 8765)")
    doctor = commands.add_parser("doctor", help="Check Python, Git, and harness startup")
    doctor.add_argument("--repo", type=Path, default=Path.cwd(), help="Target checkout")
    doctor.add_argument("--harness", action="append", choices=HARNESSES,
                        help="Check this harness (repeatable)")
    auto = commands.add_parser("run", help="Run all pending phases of an existing run")
    auto.add_argument("id")
    for phase in HANDOFF_FIELDS:
        auto.add_argument(f"--{phase}", choices=HARNESSES)
    workflow = commands.add_parser("workflow", help="Start a named software workflow")
    workflow.add_argument("name", nargs="?")
    workflow.add_argument("--list", action="store_true", help="List available workflows")
    sdlc = commands.add_parser("sdlc", help="Plan, build, test, review, and document a software change")
    for recipe in (workflow, sdlc):
        recipe.add_argument("request", nargs="?")
        recipe.add_argument("--from", dest="source", metavar="RUN", help="Reuse an accepted plan")
        recipe.add_argument("--repo", type=Path)
        recipe.add_argument("--criterion", action="append", default=[])
        recipe.add_argument("--worktree", action="store_true", help="Create a branch and an isolated Git worktree")
        recipe.add_argument("--worktree-config", action="store_true", help="Copy current atb.toml into the isolated worktree")
        recipe.add_argument("--check", help="Trusted test command for this run")
        recipe.add_argument("--human-review", action="store_true",
                            help="Pause for human approval after plan and design phases")
        recipe.add_argument("--repairs", type=int, default=1, help="Automatic repairs per invocation")
        for phase in HANDOFF_FIELDS:
            recipe.add_argument(f"--{phase}", choices=HARNESSES)
    add_factory_cli(commands)
    args = parser.parse_args()
    if args.action == "workflow" and args.list:
        try:
            config = read_config((args.repo or Path.cwd()) / "atb.toml")
        except FileNotFoundError:
            config = {}
        except (OSError, ValueError) as error:
            parser.exit(2, f"atb: {error}\n")
        custom = config.get("workflows", {})
        if not isinstance(custom, dict):
            parser.error("atb.toml: [workflows] must map names to phase lists")
        print(*dict.fromkeys((*RECIPES, *custom)), sep="\n")
        return 0
    if args.action == "workflow" and not args.name:
        parser.error("provide a workflow name or --list")
    if getattr(args, "repairs", 0) < 0:
        parser.error("--repairs cannot be negative")
    home = Path(os.environ.get("TOOLBELT_HOME", "~/.local/state/agent-toolbelt")).expanduser().resolve()
    try:
        if args.action == "watch":
            directory = args.pixtuoid if args.pixtuoid is not None else args.pixel_agents
            return watch_office(home, args) if directory is None else watch_snapshot(home, args, directory)
        if args.action == "pr-review":
            return run_pr_review(args, home, launch_harness)
        if args.action == "tui":
            return browse_runs(home, args)
        if args.action == "serve":
            from run_server import serve
            return serve(home, args)
        if args.action == "doctor":
            repo = args.repo.resolve(strict=True)
            if not repo.is_dir():
                raise ValueError(f"Not a directory: {repo}")
            harnesses = args.harness
            if not harnesses:
                if sys.version_info >= (3, 11):
                    harnesses = project_harnesses(repo, args, {"harnesses": {}}).values()
                else:
                    harnesses = ("codex",)
            return run_doctor(repo, tuple(dict.fromkeys(harnesses)))
        home.mkdir(parents=True, exist_ok=True, mode=0o700)
        with closing(sqlite3.connect(home / "runs.db")) as db, db:
            db.row_factory = sqlite3.Row
            db.executescript("""
                CREATE TABLE IF NOT EXISTS runs(id TEXT PRIMARY KEY, request TEXT, criteria TEXT,
                    repo TEXT, baseline TEXT, command TEXT, new_project INTEGER, phase TEXT, turn INTEGER);
                CREATE TABLE IF NOT EXISTS events(id INTEGER PRIMARY KEY, task TEXT, kind TEXT,
                    timestamp TEXT DEFAULT CURRENT_TIMESTAMP, data TEXT);
                CREATE INDEX IF NOT EXISTS task_events ON events(task,id);
                CREATE TABLE IF NOT EXISTS logs(id INTEGER PRIMARY KEY, task TEXT, body TEXT);
            """)
            ensure_factory_schema(db)
            ensure_run_admin_schema(db)
            if args.action == "factory":
                return dispatch_factory(db, args, home, create_recipe_run, run_history,
                                        snapshot, drive, render)
            if args.action == "runs":
                return list_runs(db, args)
            if args.action in ("archive", "restore", "trash"):
                return mutate_visibility(db, args)
            if args.action == "status":
                db.execute("BEGIN")
            if args.action in ("start", "approve") or getattr(args, "result", None):
                db.execute("BEGIN IMMEDIATE")
            if args.action in ("workflow", "sdlc"):
                with ExitStack() as resources, db:
                    db.execute("BEGIN IMMEDIATE")
                    args.id, worktree = create_recipe_run(db, args, home, resources)
                print(f"Run {args.id}", file=sys.stderr, flush=True)
                if worktree:
                    print(f"Worktree {worktree['path']} ({worktree['branch']})",
                          file=sys.stderr, flush=True)
                args.action = "run"
                return drive(db, args, render, home, args.repairs)
            if args.action in ("run", "resume"):
                started = db.execute("SELECT data FROM events WHERE task=? AND kind='started'",
                                     (args.id,)).fetchone()
                recipe = json.loads(started[0]).get("recipe") if started else None
                automatic = args.action == "run" or (
                    recipe and not (args.result or args.harness or args.prompt)
                )
                if automatic:
                    args.action = "run"
                    return drive(db, args, render, home, recipe["repairs"] if recipe else 0)
            return dispatch(db, args, render, home)
    except KeyboardInterrupt:
        parser.exit(130, "atb: interrupted\n")
    except (OSError, sqlite3.Error, ValueError, subprocess.SubprocessError) as error:
        parser.exit(2, f"atb: {error}\n")


# Versioned handoff fields. Legacy results can omit schema_version.
HANDOFF_FIELDS = {
    "explore": {"relevant_paths": ["repo-relative path"],
                "baseline": "Observed starting behavior and checks",
                "next_action": "Recommended change and verification"},
    "implement": {"changed_paths": ["repo-relative path"],
                  "checks": ["Command and observed result"],
                  "open_issues": ["Remaining issue, if any"]},
    "verify": {"verdict": "pass or repair",
               "findings": ["Evidence against the acceptance criteria"]},
    "prompt": {"answer": "Answer to the request"},
    "plan": {"steps": ["Concrete implementation step"],
             "affected_paths": ["repo-relative path"],
             "checks": ["How to verify the change"]},
    "design": {"markdown": "Proposed design, alternatives and tradeoffs"},
    "review": {"verdict": "pass or repair",
               "findings": ["Evidence against the acceptance criteria"]},
    "document": {"markdown": "Documentation for the delivered change"},
}


def project_harnesses(repo, args, recipe):
    path = Path(repo) / ".toolbelt-harnesses.json"
    try:
        profile = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        profile = {}
    except json.JSONDecodeError as error:
        raise ValueError(f"{path.name}: {error}") from error
    if not isinstance(profile, dict) or any(
        phase not in HANDOFF_FIELDS or harness not in HARNESSES
        for phase, harness in profile.items()
    ):
        raise ValueError(f"{path.name}: expected an object mapping phases to supported harnesses")
    if recipe:
        try:
            configured = read_config(Path(repo) / "atb.toml").get("harnesses", {})
        except FileNotFoundError:
            configured = {}
        if not isinstance(configured, dict) or any(
            phase not in HANDOFF_FIELDS or harness not in HARNESSES
            for phase, harness in configured.items()
        ):
            raise ValueError("atb.toml: [harnesses] must map agent phases to supported harnesses")
        profile = {**profile, **configured, **recipe["harnesses"]}
    return {phase: getattr(args, phase, None) or profile.get(phase) or ("codex" if recipe else None)
            for phase in HANDOFF_FIELDS}


def handoff_details(result, phase, skills=None):
    fields = HANDOFF_FIELDS[phase]
    if "schema_version" not in result:
        if phase == "document" or ((fields.keys() | {"pr", "applied_skills"}) - {"verdict"}) & result.keys():
            raise ValueError("Structured handoffs require schema_version 1")
        return {}
    version = result["schema_version"]
    if type(version) is not int or version != 1:
        raise ValueError("Unsupported schema_version; expected 1")
    unknown = result.keys() - fields.keys() - {"schema_version", "attempt", "summary", "transcript", "applied_skills"}
    if phase == "document":
        unknown -= {"pr"}
    if unknown:
        raise ValueError("Unexpected handoff fields: " + ", ".join(sorted(unknown)))
    details = {}
    if "applied_skills" in result:
        applied = result["applied_skills"]
        if not isinstance(applied, dict) or any(
            not name.strip() or not name.isprintable() or not isinstance(note, str) or not note.strip() or len(note) > 300
            for name, note in applied.items()
        ):
            raise ValueError("applied_skills must map skill names to short contribution notes")
        if skills is not None and applied.keys() - {skill.name for skill in skills}:
            raise ValueError("applied_skills contains a skill outside this assignment")
        details["applied_skills"] = applied
    if "transcript" in result and not isinstance(result["transcript"], str):
        raise ValueError("transcript must be a string")
    for name, example in fields.items():
        value = result.get(name)
        if isinstance(example, list):
            valid = isinstance(value, list) and len(value) <= 20 and all(
                isinstance(item, str) and item.strip() and len(item) <= 300 for item in value
            )
        else:
            valid = isinstance(value, str) and bool(value.strip()) and len(value) <= (20000 if name == "markdown" else 1000)
        if not valid:
            expected = ("a JSON array of at most 20 nonblank strings, each up to 300 characters"
                        if isinstance(example, list) else "nonblank text within the schema limit")
            received = "missing" if name not in result else type(value).__name__
            raise ValueError(f"Invalid {phase} handoff field: {name} (expected {expected}; received {received})")
        details[name] = value
    if phase == "document":
        pr = result.get("pr")
        if not isinstance(pr, dict) or pr.keys() != PR_FIELDS.keys():
            raise ValueError("Document handoff requires all PR fields: " + ", ".join(PR_FIELDS))
        for name, value in pr.items():
            if not isinstance(value, str) or not value.strip() or len(value) > PR_FIELDS[name][1]:
                raise ValueError(f"Invalid document handoff field: pr.{name}")
            try:
                value.encode("utf-8")
            except UnicodeEncodeError:
                raise ValueError(f"Document handoff field pr.{name} must contain valid Unicode") from None
        details["pr"] = pr
    return {"schema_version": version, **details}


def handoff_snapshot(row, history, *, for_prompt=False):
    latest = {}
    checks = {}
    approvals = {}
    inherited = history[0].get("plan")
    if inherited:
        latest["plan"] = {**inherited, "source_run": history[0]["source"]}
    previous_phase = "plan" if inherited else None
    for entry in history:
        kind = entry["type"]
        if kind == "handoff":
            previous_phase = entry["phase"]
            if entry["phase"] == "implement":
                checks.clear()
                for phase in ("verify", "review", "document"):
                    latest.pop(phase, None)
            latest[entry["phase"]] = entry
        elif kind == "approval_granted":
            approvals[entry["phase"]] = {k: entry[k] for k in ("id", "phase", "attempt", "log")}
        elif kind in ("checked", "verified"):
            check_phase = entry.get("phase", "verify")
            phase_checks = checks.setdefault(check_phase, [])
            if phase_checks and phase_checks[-1].get("attempt") != entry.get("attempt"):
                phase_checks.clear()
            phase_checks.append(entry)
    detailed_phases = {previous_phase}
    if row["phase"] in ("implement", "verify", "review", "document"):
        detailed_phases.update(("plan", "design", "implement"))
    evidence = []
    for entry in latest.values():
        item = {k: entry[k] for k in ("phase", "attempt", "summary", "log", "source_run") if k in entry}
        # A linked plan in an older database may have no retrievable log ID.
        include_details = for_prompt and entry["phase"] in detailed_phases
        if "details" in entry and (include_details or "log" not in item):
            item["details"] = entry["details"]
        evidence.append(item)
    results = []
    for entry in (check for phase_checks in checks.values() for check in phase_checks):
        passed = (entry["passed"] if entry["type"] == "checked" else
                  entry["exit_code"] == 0 and entry["verdict"] == "pass" and entry["before"] == entry["after"])
        item = {k: entry[k] for k in ("check", "phase", "attempt", "log", "exit_code", "after") if k in entry}
        if entry.get("criterion_id") is not None:
            item["criterion_id"] = entry["criterion_id"]
        item["passed"] = passed
        if for_prompt and not passed:
            item.update({k: entry[k] for k in ("command", "output_tail") if k in entry})
        results.append(item)
    phase = row["phase"]
    recipe = history[0].get("recipe") or {}
    snapshot = dict(
        schema_version=1, task=row["id"], phase=phase,
        attempt=None if phase in ("completed", "abandoned") else f"{row['id']}/{row['turn']}/{phase}",
        human_review=recipe.get("human_review", []),
        pending_approval=None if phase == "abandoned" else pending_approval(history),
        approvals=[grant for phase, grant in approvals.items() if latest.get(phase, {}).get("log") == grant["log"]],
        handoffs=evidence, checks=results,
    )
    if not for_prompt:
        snapshot.update(request=row["request"], workspace=row["repo"], criteria=json.loads(row["criteria"]),
                        last_event=history[-1]["type"], diagnostic=history[-1].get("diagnostic"))
    return snapshot


def opencode_answer(stdout):
    """Extract the final assistant step from OpenCode's JSONL output."""
    parts = []
    for number, line in enumerate(stdout.splitlines(), 1):
        if not line.strip():
            continue
        try:
            event = json.loads(line)
        except json.JSONDecodeError as error:
            raise ValueError(f"OpenCode: invalid JSONL event at line {number}") from error
        if not isinstance(event, dict):
            raise ValueError(f"OpenCode: expected a JSON object at line {number}")
        kind = event.get("type")
        if kind == "error":
            raise ValueError(f"OpenCode reported an error event at line {number}")
        if kind in ("step_start", "tool_use"):
            parts.clear()
        elif kind == "text":
            part = event.get("part")
            if not isinstance(part, dict) or not isinstance(part.get("text"), str):
                raise ValueError(f"OpenCode: invalid text event at line {number}")
            parts.append(part["text"])
    answer = "".join(parts)
    if not answer.strip():
        raise ValueError("OpenCode returned no final assistant text")
    return answer


def launch_harness(name, prompt, repo, phase, metrics=None, diff_only=False):
    """Capture only the harness's final answer; keep diagnostics on stderr."""
    with tempfile.TemporaryDirectory(prefix="toolbelt-") as directory:
        output = Path(directory) / "handoff.json"
        if name == "codex":
            sandbox = "workspace-write" if phase == "implement" else "read-only"
            command = ["codex", "exec", "--sandbox", sandbox]
            if diff_only:
                command += ["--ignore-user-config", "--disable", "shell_tool", "-c", 'web_search="disabled"']
            command += ["--output-last-message", str(output), "--json", "-"]
        elif name == "pi":
            command = ["pi", "--mode", "json", "--print"]
            if diff_only:
                command += ["--no-tools", "--no-extensions", "--no-skills", "--no-prompt-templates"]
        else:
            command = {
                "claude": ["claude", "-p", "--output-format", "text", prompt],
                "opencode": ["opencode", "run", "--format", "json", prompt],
                "gemini": ["gemini", "--output-format", "text", "-p", prompt],
                "agy": ["agy", "-p", prompt, "--output-format", "json"],
                "grok": ["grok", "-p", prompt],
            }[name]
            prompt = ""
        process = run_external(command, cwd=repo, input=prompt, text=True,
                               stdout=subprocess.PIPE,
                               stderr=subprocess.PIPE if name == "pi" else None, check=False)
        if metrics is not None:
            metrics["tokens"] = token_counts(name, process.stdout)
            metrics["turns"] = reported_turns(name, process.stdout)
        if process.returncode != 0:
            diagnostic = f"{name} exited with code {process.returncode}"
            if name == "pi" and process.stderr:
                detail = compact_diagnostic(process.stderr)
                if detail:
                    diagnostic += ": " + detail
            raise ValueError(diagnostic)
        answer = output.read_text(encoding="utf-8") if name == "codex" else process.stdout
        if name == "opencode":
            answer = opencode_answer(answer)
        if name == "pi":
            answer = pi_answer(answer)
        if name == "agy":
            try:
                result = json.loads(answer)
            except json.JSONDecodeError as error:
                raise ValueError("agy returned invalid JSON output") from error
            if not isinstance(result, dict) or result.get("status") != "SUCCESS":
                raise ValueError("agy did not report a successful run")
            answer = result.get("response")
            if not isinstance(answer, str) or not answer.strip():
                raise ValueError("agy returned no final response")
        lines = answer.strip().splitlines()
        if len(lines) >= 3 and lines[0] in ("```json", "```") and lines[-1] == "```":
            answer = "\n".join(lines[1:-1])
        return answer


def create_recipe_run(db, args, home, resources):
    name = "sdlc" if args.action == "sdlc" else args.name
    source = None
    plan = None
    if args.source:
        source = db.execute("SELECT * FROM runs WHERE id=?", (args.source,)).fetchone()
        if source is None:
            raise ValueError(f"Unknown source run {args.source}")
        plans = db.execute("""SELECT data FROM events WHERE task=? AND kind='handoff'
                              ORDER BY id DESC""", (args.source,))
        plan = next((item for item in (json.loads(row[0]) for row in plans)
                     if item["phase"] == "plan" and item.get("details")), None)
        if plan is None:
            raise ValueError(f"Run {args.source} has no accepted plan")
        pending = pending_approval(run_history(db, args.source))
        if pending and pending["log"] == plan["log"]:
            raise ValueError(f"Run {args.source} has a plan waiting for human approval")
    repo = args.repo.resolve(strict=True) if args.repo else (
        Path(source["repo"]) if source else Path.cwd().resolve()
    )
    if source and repo != Path(source["repo"]):
        raise ValueError("--from must reuse a plan from the same checkout")
    if home == repo or repo in home.parents:
        raise ValueError("Place TOOLBELT_HOME outside the target repository")
    request = args.request if args.request is not None else (source["request"] if source else "")
    criteria = args.criterion or (json.loads(source["criteria"]) if source else [])
    if not request.strip() or any(not criterion.strip() for criterion in criteria):
        raise ValueError("Provide a request and nonempty criteria")
    copy_config = getattr(args, 'worktree_config', False)
    if copy_config and not args.worktree:
        raise ValueError('--worktree-config requires --worktree')
    config_content = (repo / 'atb.toml').read_bytes() if copy_config and (repo / 'atb.toml').is_file() else None
    task = uuid.uuid4().hex
    worktree = None
    if args.worktree:
        repo, worktree = resources.enter_context(isolated_checkout(repo, home, task))
        if config_content is not None:
            config_path = repo / 'atb.toml'
            if config_path.is_symlink():
                config_path.unlink()
            config_path.write_bytes(config_content)
    elif source:
        started = db.execute("SELECT data FROM events WHERE task=? AND kind='started'",
                             (args.source,)).fetchone()
        worktree = json.loads(started[0]).get("worktree") if started else None
    recipe = resolve_recipe(repo, name, args.check, HANDOFF_FIELDS)
    criterion_checks = getattr(args, "criterion_checks", None)
    if criterion_checks:
        factory_phases = ("plan", "design", "implement", "test", "review", "document")
        if recipe["phases"] != list(factory_phases):
            raise ValueError("Factory sprint workflow must use exactly plan, design, implement, test, review, "
                             "and document phases in that order")
    recipe["repairs"] = args.repairs
    if args.human_review:
        recipe["human_review"] = [phase for phase in recipe["phases"] if phase in APPROVABLE_PHASES]
        if not recipe["human_review"]:
            raise ValueError("--human-review requires a plan or design phase")
    recipe["harnesses"] = {phase: getattr(args, phase) for phase in HANDOFF_FIELDS
                           if getattr(args, phase)}
    if criterion_checks:
        recipe["criterion_checks"] = criterion_checks
        recipe["commands"]["test"] = None
    initial = snapshot(repo)
    db.execute("""INSERT INTO runs(id, request, criteria, repo, baseline, command,
                                    new_project, phase, turn)
                  VALUES(?,?,?,?,?,?,?,?,1)""",
               (task, request, json.dumps(criteria), str(repo), json.dumps(initial),
                recipe["commands"].get("test", ""), False, recipe["phases"][0]))
    context = {key: plan[key] for key in ("phase", "summary", "details", "log") if key in plan} if plan else None
    event(db, task, "started", baseline=initial, recipe=recipe, source=args.source, plan=context,
          worktree=worktree)
    return task, worktree


def drive(db, args, render, home, repairs):
    while True:
        with db:
            code = dispatch(db, args, render, home)
            phase = db.execute("SELECT phase FROM runs WHERE id=?", (args.id,)).fetchone()[0]
        if code == 1 and phase == "implement" and repairs:
            repairs -= 1
            print(f"atb: retrying implementation ({repairs} automatic repairs left)", file=sys.stderr)
            continue
        if code == 1:
            print(f"atb: verification failed; run stopped at {phase}. "
                  f"See `atb status {args.id} --events`.", file=sys.stderr)
        if code or phase in ("completed", "abandoned"):
            return code


def recipe_target(recipe, phase, passed):
    phases = recipe["phases"]
    index = phases.index(phase)
    if passed:
        return phases[index + 1] if index + 1 < len(phases) else "completed"
    return "implement" if "implement" in phases[:index] else phase


def elapsed_ms(start):
    return (time.monotonic_ns() - start) // 1_000_000


def phase_metrics(history):
    metrics = {}
    for entry in history:
        kind = entry["type"]
        measured = kind in ("attempt_finished", "checked", "verified") and "duration_ms" in entry
        loaded = kind == "attempt_started" and "skills" in entry
        applied = kind == "handoff" and "applied_skills" in entry.get("details", {})
        if not (measured or loaded or applied):
            continue
        aggregate = metrics.setdefault(entry["phase"], {
            "duration_ms": None, "executions": 0, "token_reports": 0, "tokens": None, "turn_reports": 0, "turns": None,
            "loaded_skills": {}, "applied_skills": {}, "skill_application_reports": 0})
        if loaded:
            for skill in entry["skills"]:
                name = skill["name"]
                aggregate["loaded_skills"][name] = aggregate["loaded_skills"].get(name, 0) + 1
        if applied:
            aggregate["skill_application_reports"] += 1
            for name in entry["details"]["applied_skills"]:
                aggregate["applied_skills"][name] = aggregate["applied_skills"].get(name, 0) + 1
        if not measured:
            continue
        if entry.get("turns"):
            aggregate["turn_reports"] += 1
            turns = aggregate["turns"] or {}
            for unit, count in entry["turns"].items():
                turns[unit] = turns.get(unit, 0) + count
            aggregate["turns"] = turns
        aggregate["duration_ms"] = (aggregate["duration_ms"] or 0) + entry["duration_ms"]
        aggregate["executions"] += 1
        if entry.get("tokens") is not None:
            aggregate["token_reports"] += 1
            if aggregate["tokens"] is None:
                aggregate["tokens"] = {}
            for name, value in entry["tokens"].items():
                aggregate["tokens"][name] = aggregate["tokens"].get(name, 0) + value
    return metrics


def recipe_checks(db, row, recipe, token):
    phase, task = row["phase"], row["id"]
    repo = Path(row["repo"])
    names = ("test",) if phase == "test" else QUALITY_CHECKS
    criterion_checks = recipe.get("criterion_checks", []) if phase == "test" else []
    passed = True
    checks = ([ (f"criterion:{item['id']}", item["command"], item["id"]) for item in criterion_checks]
              if criterion_checks else [(name, recipe["commands"].get(name), None) for name in names])
    for name, command, criterion_id in checks:
        if command is None:
            continue
        before = snapshot(repo)
        started = time.monotonic_ns()
        result = run_external(command, shell=True, cwd=repo, stdout=subprocess.PIPE,
                              stderr=subprocess.STDOUT)
        duration = elapsed_ms(started)
        output = result.stdout.decode(errors="replace")
        after = snapshot(repo)
        check_passed = result.returncode == 0 and before == after
        passed = passed and check_passed
        log = db.execute("INSERT INTO logs(task,body) VALUES(?,?)", (task, output)).lastrowid
        event(db, task, "checked", attempt=token, phase=phase, check=name, command=command,
              criterion_id=criterion_id,
              exit_code=result.returncode, before=before, after=after, passed=check_passed,
              output_tail=output[-1500:], log=log, duration_ms=duration, tokens=None)
        if before != after:
            break
    target = recipe_target(recipe, phase, passed)
    event(db, task, "phase_finished", attempt=token, phase=phase, next=target, passed=passed,
          diagnostic=None if passed else f"{phase} checks failed. See checked events for evidence.")
    db.execute("UPDATE runs SET phase=?, turn=turn+1 WHERE id=?", (target, task))
    print(target)
    return int(not passed)


def pending_approval(history):
    latest = next((entry for entry in reversed(history)
                   if entry["type"] in ("approval_requested", "approval_granted")), None)
    if latest and latest["type"] == "approval_requested":
        return {key: latest[key] for key in ("phase", "attempt", "log", "next")}
    return None


def run_status(row, history):
    last_attempt = next((entry for entry in reversed(history)
                         if entry["type"] in ("attempt_started", "attempt_finished")), None)
    approval = None if row["phase"] == "abandoned" else pending_approval(history)
    latest = history[-1]
    stop_reason = latest.get("diagnostic")
    if latest["type"] == "attempt_started":
        stop_reason = "No outcome recorded. Confirm the harness has stopped before retrying."
    elif latest["type"] == "verified" and latest["next"] == "implement":
        stop_reason = "Verification failed. See the verified event for evidence."
    if approval:
        stop_reason = f"Waiting for human approval of {approval['phase']} (log {approval['log']})."
    return dict(dict(row), criteria=json.loads(row["criteria"]), baseline=json.loads(row["baseline"]),
                history=history, last_attempt=last_attempt, stop_reason=stop_reason,
                recipe=history[0].get("recipe"), worktree=history[0].get("worktree"),
                phase_metrics=phase_metrics(history), pending_approval=approval)


def find_runs(db, repo, include_all, view="visible", query=""):
    return admin_find_runs(db, repo, include_all, view=view, query=query)


def list_runs(db, args):
    repo = (args.repo or Path.cwd()).resolve()
    print("RUN ID  WORKFLOW  PHASE  VISIBILITY  STARTED (UTC)  REQUEST")
    for row in find_runs(db, repo, args.all, view=args.view, query=args.query):
        print("{id}  {workflow}  {phase}  {visibility}  {timestamp}  {request}".format(**row))
    return 0


def mutate_visibility(db, args):
    if args.action == "trash" and not args.yes:
        raise ValueError("Confirm with --yes to move a run to trash")
    result = apply_visibility(db, args.id, args.action)
    print("{id}  {visibility}  revision {revision}".format(**result))
    return 0


def run_history(db, task):
    return admin_run_history(db, task)


def browse_runs(home, args):
    path = home / "runs.db"
    uri = path.as_uri() + "?mode=ro"
    repo = (args.repo or Path.cwd()).resolve()

    def load_runs(view="visible", query=""):
        if not path.is_file():
            return []
        with closing(sqlite3.connect(uri, uri=True)) as db:
            db.row_factory = sqlite3.Row
            return list(find_runs(db, repo, args.all, view=view, query=query))

    def load_report(task):
        with closing(sqlite3.connect(uri, uri=True)) as db:
            db.row_factory = sqlite3.Row
            db.execute("BEGIN")
            row = db.execute("SELECT * FROM runs WHERE id=?", (task,)).fetchone()
            if row is None:
                return "Run no longer available. Press Esc to return to the list."
            return render_report(run_status(row, run_history(db, task)))

    def load_events(task, after_id):
        if not path.is_file():
            return []
        with closing(sqlite3.connect(uri, uri=True)) as db:
            db.row_factory = sqlite3.Row
            rows = db.execute("SELECT id,kind,timestamp,data FROM events WHERE task=? AND id>? ORDER BY id",
                              (task, after_id))
            return [dict(id=row["id"], type=row["kind"], timestamp=row["timestamp"],
                         **json.loads(row["data"])) for row in rows]

    def mutate_run(task, action):
        with closing(sqlite3.connect(path)) as db:
            db.row_factory = sqlite3.Row
            ensure_run_admin_schema(db)
            return apply_visibility(db, task, action)

    from tui_presentation import preferences
    options = preferences(repo, args.refresh, args.theme, args.language)
    from tui_tasks import launch_task, launch_worker
    launcher = lambda repository, request, workflow, check, harness: launch_task(home, repository, request, workflow, check, harness)
    return run_tui(load_runs, load_report, "All projects" if args.all else str(repo), load_events,
                   launch_task=launcher, launch_repo=str(repo),
                   resume_task=lambda task: launch_worker(home, ["resume", task], repo),
                   mutate_run=mutate_run, toolbelt_home=None if args.all else home,
                   **options)


def record_publication(db, task, commit, target, branch):
    publication = dict(commit=commit, target=target.lower(), branch=branch)
    with db:
        db.execute("BEGIN IMMEDIATE")
        previous = db.execute("""SELECT data FROM events
                                 WHERE task=? AND kind='publication_commit'""", (task,)).fetchone()
        if previous:
            if json.loads(previous[0]) != publication:
                raise ValueError("This run already has a different recorded publication commit")
        else:
            event(db, task, "publication_commit", **publication)


def record_published_pr(db, task, url):
    with db:
        db.execute("BEGIN IMMEDIATE")
        rows = db.execute("""SELECT data FROM events
                             WHERE task=? AND kind='pr_published'""", (task,))
        if not any(json.loads(row[0])["url"] == url for row in rows):
            event(db, task, "pr_published", url=url)


def dispatch(db, args, render, home, raw=None, expected_phase=None, skills=None):
    if args.action == "start":
        repo = args.repo.resolve(strict=True)
        if home == repo or repo in home.parents:
            raise ValueError("Place TOOLBELT_HOME outside the target repository")
        command = args.check or (repo / ".toolbelt-check").read_text().strip()
        if not command.strip() or not all(c.strip() for c in args.criterion):
            raise ValueError("Provide a verification command and nonempty criteria")
        task = uuid.uuid4().hex
        initial = snapshot(repo)
        db.execute("""INSERT INTO runs(id, request, criteria, repo, baseline, command,
                                        new_project, phase, turn)
                      VALUES(?,?,?,?,?,?,?,'explore',1)""",
                   (task, args.request, json.dumps(args.criterion), str(repo),
                    json.dumps(initial), command, args.new))
        event(db, task, "started", baseline=initial)
        print(task)
        return 0
    task = args.id
    row = db.execute("SELECT * FROM runs WHERE id=?", (task,)).fetchone()
    if row is None:
        raise ValueError("Unknown run " + task)
    phase, turn = row["phase"], row["turn"]
    if phase == "abandoned" and args.action not in ("status", "report"):
        raise ValueError("This run was abandoned and cannot be resumed")
    if expected_phase is not None and phase != expected_phase:
        raise ValueError(f"Run moved from {expected_phase} to {phase}; retry from its current phase")
    history = run_history(db, task)
    recipe = history[0].get("recipe")
    if args.action == "pr":
        return run_pr(run_status(row, history), args, home, snapshot,
                      lambda commit, target, branch: record_publication(db, task, commit, target, branch),
                      lambda url: record_published_pr(db, task, url))
    if args.action == "report":
        print(render_report(run_status(row, history)))
        return 0
    if args.action == "status":
        if args.log is not None:
            log = db.execute("SELECT body FROM logs WHERE id=? AND task=?", (args.log, task)).fetchone()
            if log is None:
                raise ValueError("Unknown log")
            print(log[0])
        elif args.handoff:
            print(json.dumps(handoff_snapshot(row, history), separators=(",", ":")))
        elif args.events:
            for item in history:
                print(json.dumps(dict(run=task, **item)))
        elif args.agents:
            print(json.dumps(project_agents(history, task), indent=2))
        else:
            print(json.dumps(run_status(row, history), indent=2))
        return 0
    approval = pending_approval(history)
    token = f"{task}/{turn}/{phase}"
    if args.action == "approve":
        if not approval or approval["attempt"] != token:
            raise ValueError("This run has no pending human approval")
        if args.log != approval["log"]:
            raise ValueError(f"Pending {phase} handoff is log {approval['log']}; review that exact log")
        event(db, task, "approval_granted", **approval)
        db.execute("UPDATE runs SET phase=?, turn=turn+1 WHERE id=?", (approval["next"], task))
        print(approval["next"])
        return 0
    if approval:
        if raw is not None or getattr(args, "result", None):
            raise ValueError("A handoff already awaits human approval")
        print(f"atb: waiting for human approval of {phase} (log {approval['log']}). "
              f"See `atb status {task} --log {approval['log']}`.", file=sys.stderr)
        return APPROVAL_REQUIRED
    if phase == "completed":
        if getattr(args, "result", None) or getattr(args, "harness", None) or raw is not None:
            raise ValueError("Run already completed")
        print("completed")
        return 0
    if phase in COMMAND_PHASES:
        if args.action != "run":
            raise ValueError(f"{phase} runs a project command; use atb resume {task}")
        db.execute("BEGIN IMMEDIATE")
        current = db.execute("SELECT phase,turn FROM runs WHERE id=?", (task,)).fetchone()
        if current["phase"] == "abandoned":
            raise ValueError("This run was abandoned and cannot be resumed")
        if current["phase"] != phase or current["turn"] != turn:
            raise ValueError("Run advanced while preparing the check; resume from its current phase")
        return recipe_checks(db, row, recipe, token)
    if args.action == "run":
        harness = project_harnesses(row["repo"], args, recipe)[phase]
        if harness is None:
            raise ValueError(f"Set --{phase} or configure {phase} in .toolbelt-harnesses.json")
        resume = argparse.Namespace(action="resume", id=task, result=None, harness=harness)
        try:
            return dispatch(db, resume, render, home, expected_phase=phase)
        except (OSError, sqlite3.Error, ValueError, subprocess.SubprocessError) as error:
            raise ValueError(f"{phase} ({harness}): {error}") from error
    if raw is None and not args.result and skills is None:
        skills = load_phase_skills(row["repo"], phase, HANDOFF_FIELDS)
    if args.harness and raw is None:
        prompt = io.StringIO()
        manual = argparse.Namespace(**vars(args))
        manual.harness = None
        with redirect_stdout(prompt):
            dispatch(db, manual, render, home, expected_phase=phase, skills=skills)
        action = ("Apply the requested change in the checkout." if phase == "implement" else
                  "Inspect the checkout without editing files.")
        invocation = uuid.uuid4().hex
        attempt = dict(invocation=invocation, attempt=token, phase=phase, harness=args.harness,
                       run_id=task, work_id=f"{task}/{phase}", attempt_id=token,
                       subject_id=invocation, parent_id=None,
                       role=ROLE_BY_PHASE.get(phase))
        with db:
            db.execute("BEGIN IMMEDIATE")
            current = db.execute("SELECT phase,turn FROM runs WHERE id=?", (task,)).fetchone()
            if current is None or current["phase"] == "abandoned":
                raise ValueError("This run was abandoned and cannot be resumed")
            if current["phase"] != phase or current["turn"] != turn:
                raise ValueError("Run advanced while preparing the harness; retry from its current phase")
            event(db, task, "attempt_started", **attempt,
                  skills=[dict(name=skill.name, sha256=skill.sha256,
                               **{"url" if skill.source.startswith("https://") else "path": skill.source})
                          for skill in skills])
        metrics = {"duration_ms": 0, "tokens": None, "turns": None}
        try:
            repo = Path(row["repo"])
            before = snapshot(repo) if recipe and phase != "implement" else None
            started = time.monotonic_ns()
            try:
                answer = launch_harness(args.harness, prompt.getvalue() + action + "\n",
                                        row["repo"], phase, metrics=metrics)
            finally:
                metrics["duration_ms"] = elapsed_ms(started)
            if before is not None and before != snapshot(repo):
                raise ValueError(f"{phase} changed the checkout; inspect the changes before retrying")
            db.execute("BEGIN IMMEDIATE")
            code = dispatch(db, args, render, home, raw=answer, expected_phase=phase, skills=skills)
            outcome = "verification_rejected" if code else "accepted"
            diagnostic = "Verification failed. See the verified event for evidence." if code else None
            event(db, task, "attempt_finished", **attempt, **metrics, outcome=outcome, diagnostic=diagnostic)
        except (KeyboardInterrupt, OSError, sqlite3.Error, ValueError, subprocess.SubprocessError) as error:
            db.rollback()
            interrupted = isinstance(error, KeyboardInterrupt)
            with db:
                event(db, task, "attempt_finished", **attempt, **metrics,
                      outcome="interrupted" if interrupted else "failed",
                      diagnostic="Interrupted by user" if interrupted else str(error)[:1000])
            if interrupted:
                print(f"atb: interrupted during {phase} ({args.harness})", file=sys.stderr)
                return 130
            raise
        return code
    if raw is None and not args.result:
        if phase in AGENT_PHASES:
            print(f"{AGENT_PHASES[phase]}\nTask: {row['request']}")
        else:
            print(render(phase, row["request"]))
        if skills:
            print("Use these project skills within the phase rules. Preserve Toolbelt's JSON handoff format.")
            for skill in skills:
                print(f"\nProject skill {skill.name!r} ({skill.source}):")
                print(skill.text)
        context = handoff_snapshot(row, history, for_prompt=True)
        if context["handoffs"] or context["checks"]:
            print("Current phase evidence (JSON):", json.dumps(context, separators=(",", ":")))
        print("Criteria:", *json.loads(row["criteria"]), sep="\n- ")
        print("Repository:", row["repo"])
        if recipe:
            if recipe["commands"]:
                print("Configured checks:", json.dumps(recipe["commands"]))
        else:
            print("Verification command:", row["command"])
        if phase == "explore":
            print("Define a small verifiable slice." if row["new_project"] else
                  "Trace the affected entry point and record baseline behavior and test results.")
            print("Initial state:", row["baseline"])
        if phase == "implement":
            print("Inspect the current checkout for partial changes before editing.")
        if skills:
            print('Optionally add "applied_skills" mapping each selected skill used to its contribution. '
                  'Use {} when none contributed.')
        print("Return one JSON object without Markdown. Replace examples with evidence. "
              "Use empty arrays where there are no entries. Array fields must contain at most 20 plain JSON strings "
              "of at most 300 characters each, never objects or nested arrays. "
              "This response format takes precedence over formatting suggested by skills.")
        example = dict(schema_version=1, attempt=token, summary="concise findings", **HANDOFF_FIELDS[phase])
        if phase in ("plan", "implement"):
            print("In the summary, capture relevant evidence about the starting behavior, "
                  "impact, and cause if investigated. Record any reproduction and its observed "
                  "result. Keep proposed checks distinct from completed ones.")
        if phase == "document":
            print("Prepare reviewer-facing PR prose in the request's language. Fill the PR sections "
                  "using the diff, acceptance criteria, and recorded checks. Distinguish observed "
                  "results from suggested test steps. For incidents, hotfixes and bug fixes, describe "
                  "impact, evidence for the root cause, and safe steps to reproduce on the base revision. "
                  "Flag unknown causes and unverified reproduction explicitly. For features and other "
                  "non-defect changes, explain the motivation and prior behavior, and use RCA only "
                  "where applicable. Include setup, expected results, deployment or rollback where "
                  "relevant. Write test steps from the repository root and preserve any working "
                  "directory changes they require. Omit private paths, credentials and raw logs.")
            example["pr"] = {name: description for name, (description, _) in PR_FIELDS.items()}
        print("Return a JSON file:", json.dumps(example))
        return 0
    if raw is None:
        raw = args.result.read_text(encoding="utf-8")
    try:
        result = json.loads(raw)
    except json.JSONDecodeError as error:
        if not args.harness:
            raise
        raise ValueError(f"{args.harness} returned an invalid handoff: {error}") from error
    if not isinstance(result, dict) or result.get("attempt") != token:
        raise ValueError("Result belongs to a different run, phase or attempt")
    summary = result.get("summary")
    if not isinstance(summary, str) or not summary.strip() or len(summary) > 5000:
        raise ValueError("Provide a summary of 1 to 5000 characters")
    details = handoff_details(result, phase, skills)
    if args.harness and not details:
        raise ValueError(f"{args.harness} must return a versioned handoff")
    verdict = result.get("verdict")
    if phase in ("review", "verify") and verdict not in ("pass", "repair"):
        raise ValueError(f"{phase.capitalize()} requires verdict pass or repair")
    if not db.in_transaction:
        db.execute("BEGIN IMMEDIATE")
    current = db.execute("SELECT phase,turn FROM runs WHERE id=?", (task,)).fetchone()
    if current is None or current["phase"] == "abandoned":
        raise ValueError("This run was abandoned and cannot be resumed")
    if current["phase"] != phase or current["turn"] != turn:
        raise ValueError("Run advanced while preparing the handoff; retry from its current phase")
    log = db.execute("INSERT INTO logs(task,body) VALUES(?,?)", (task, raw)).lastrowid
    event(db, task, "handoff", attempt=token, phase=phase, summary=summary, log=log,
          **({"details": details} if details else {}))
    passed = verdict != "repair" if phase == "review" else True
    target = (recipe_target(recipe, phase, passed) if recipe else
              {"explore": "implement", "implement": "verify"}.get(phase))
    if phase == "verify":
        repo = Path(row["repo"])
        before = snapshot(repo)
        started = time.monotonic_ns()
        check = run_external(row["command"], shell=True, cwd=repo, stdout=subprocess.PIPE,
                             stderr=subprocess.STDOUT)
        duration = elapsed_ms(started)
        output = check.stdout.decode(errors="replace")
        after = snapshot(repo)
        log = db.execute("INSERT INTO logs(task,body) VALUES(?,?)", (task, output)).lastrowid
        passed = check.returncode == 0 and before == after and verdict == "pass"
        target = recipe_target(recipe, phase, passed) if recipe else ("completed" if passed else "implement")
        event(db, task, "verified", attempt=token, command=row["command"], exit_code=check.returncode,
              before=before, after=after, verdict=verdict, output_tail=output[-1500:], log=log, next=target,
              phase=phase, duration_ms=duration, tokens=None)
    if recipe and phase == "review":
        event(db, task, "phase_finished", attempt=token, phase=phase, next=target, passed=passed,
              diagnostic=None if passed else "Review requested repairs. See the review handoff.")
    if recipe and phase in recipe.get("human_review", ()):
        event(db, task, "approval_requested", phase=phase, attempt=token, log=log, next=target)
        print("approval_required")
        return 0
    db.execute("UPDATE runs SET phase=?, turn=turn+1 WHERE id=?", (target, task))
    print(target)
    return int(not passed)
