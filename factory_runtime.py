"""Persist a first software-factory slice and link its sprint to normal ATB runs."""

import argparse
from contextlib import ExitStack
import json
import sys
import uuid
from pathlib import Path


FACTORY_SCHEMA = """
CREATE TABLE IF NOT EXISTS factory_projects(
    id TEXT PRIMARY KEY, repo TEXT NOT NULL, created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP);
CREATE TABLE IF NOT EXISTS factory_events(
    id INTEGER PRIMARY KEY, project_id TEXT NOT NULL, kind TEXT NOT NULL,
    timestamp TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP, data TEXT NOT NULL);
CREATE INDEX IF NOT EXISTS factory_project_events ON factory_events(project_id,id);
"""


def ensure_factory_schema(db):
    db.executescript(FACTORY_SCHEMA)


def event(db, project, kind, **data):
    db.execute("INSERT INTO factory_events(project_id,kind,data) VALUES(?,?,?)",
               (project, kind, json.dumps(data)))


def history(db, project):
    rows = db.execute("SELECT id,kind,timestamp,data FROM factory_events WHERE project_id=? ORDER BY id",
                      (project,))
    return [dict(id=row["id"], type=row["kind"], timestamp=row["timestamp"], **json.loads(row["data"]))
            for row in rows]


def load_json(path):
    try:
        value = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as error:
        raise ValueError(f"Cannot read JSON file {path}: {error}") from error
    if not isinstance(value, dict):
        raise ValueError(f"{path} must contain a JSON object")
    return value


def required_text(value, key, where):
    item = value.get(key)
    if not isinstance(item, str) or not item.strip():
        raise ValueError(f"{where}.{key} must be a nonempty string")
    return item.strip()


def validate_brief(value):
    for key in ("title", "problem", "users"):
        required_text(value, key, "brief")
    for key in ("constraints", "acceptance"):
        items = value.get(key, [])
        if not isinstance(items, list) or any(not isinstance(item, str) or not item.strip() for item in items):
            raise ValueError(f"brief.{key} must be a list of nonempty strings")


def validate_roadmap(value):
    required_text(value, "goal", "roadmap")
    milestones = value.get("milestones")
    if not isinstance(milestones, list) or not milestones:
        raise ValueError("roadmap.milestones must be a nonempty list")
    for index, milestone in enumerate(milestones, 1):
        if isinstance(milestone, str):
            continue
        if not isinstance(milestone, dict):
            raise ValueError(f"roadmap.milestones[{index}] must be text or an object")
        required_text(milestone, "id", f"roadmap.milestones[{index}]")
        required_text(milestone, "goal", f"roadmap.milestones[{index}]")


def validate_sprint(value):
    name = required_text(value, "name", "sprint")
    goal = required_text(value, "goal", "sprint")
    stories = value.get("stories")
    if not isinstance(stories, list) or not stories:
        raise ValueError("sprint.stories must be a nonempty list")
    story_ids, criterion_ids = set(), set()
    criteria = []
    for story_index, story in enumerate(stories, 1):
        if not isinstance(story, dict):
            raise ValueError(f"sprint.stories[{story_index}] must be an object")
        story_id = required_text(story, "id", f"story[{story_index}]")
        required_text(story, "title", f"story[{story_index}]")
        if story_id in story_ids:
            raise ValueError(f"Duplicate story ID {story_id!r}")
        story_ids.add(story_id)
        cases = story.get("criteria")
        if not isinstance(cases, list) or not cases:
            raise ValueError(f"story {story_id!r} needs at least one acceptance criterion")
        for case_index, case in enumerate(cases, 1):
            if not isinstance(case, dict):
                raise ValueError(f"criterion {story_id}[{case_index}] must be an object")
            criterion_id = required_text(case, "id", f"criterion {story_id}[{case_index}]")
            if criterion_id in criterion_ids:
                raise ValueError(f"Duplicate criterion ID {criterion_id!r}")
            criterion_ids.add(criterion_id)
            given = required_text(case, "given", criterion_id)
            when = required_text(case, "when", criterion_id)
            then = required_text(case, "then", criterion_id)
            check = required_text(case, "check", criterion_id)
            criteria.append(dict(id=criterion_id, story_id=story_id, given=given, when=when,
                                 then=then, check=check))
    return dict(name=name, goal=goal, stories=stories, criteria=criteria)


def _latest(history_rows, kind):
    return next((entry for entry in reversed(history_rows) if entry["type"] == kind), None)


def _latest_version(history_rows, kind):
    current = _latest(history_rows, kind)
    return current["version"] if current else None


def _active_runs(db, history_rows):
    active = []
    for link in (entry for entry in history_rows if entry["type"] == "sprint_run"):
        run = db.execute("SELECT id,phase FROM runs WHERE id=?", (link["run_id"],)).fetchone()
        if run and run["phase"] not in ("completed", "abandoned"):
            active.append(dict(id=run["id"], phase=run["phase"],
                               sprint_version=link["sprint_version"]))
    return active


def _require_no_active_run(db, project, rows):
    active = _active_runs(db, rows)
    if active:
        run = active[0]
        raise ValueError(f"Factory project has active sprint run {run['id']} ({run['phase']}); "
                         f"resume it before changing project versions")


def _unfinished_invocations(run_history):
    active = {}
    for entry in run_history:
        invocation = entry.get("invocation", entry.get("attempt"))
        if not invocation:
            continue
        if entry["type"] == "attempt_started":
            active[invocation] = entry
        elif entry["type"] == "attempt_finished":
            active.pop(invocation, None)
    return active


def add_cli(commands):
    parser = commands.add_parser("factory", help="Run the first software-factory workflow slice")
    sub = parser.add_subparsers(dest="factory_action", required=True)
    create = sub.add_parser("create", help="Create a factory project from a JSON brief")
    create.add_argument("brief", type=Path)
    create.add_argument("--repo", type=Path, default=Path.cwd())
    roadmap = sub.add_parser("roadmap", help="Record a versioned roadmap proposal")
    roadmap.add_argument("project")
    roadmap.add_argument("file", type=Path)
    roadmap.add_argument("--require-approval", action="store_true",
                         help="Pause sprint work until this roadmap version is approved")
    brief = sub.add_parser("revise-brief", help="Record a new brief version")
    brief.add_argument("project")
    brief.add_argument("file", type=Path)
    approve = sub.add_parser("approve", help="Approve the exact pending roadmap version")
    approve.add_argument("project")
    approve.add_argument("--version", type=int, required=True)
    approve.add_argument("--note", default="")
    sprint = sub.add_parser("sprint", help="Record a versioned sprint with stable story and criterion IDs")
    sprint.add_argument("project")
    sprint.add_argument("file", type=Path)
    run = sub.add_parser("start-sprint", help="Start a linked sdlc-design workflow for the current sprint")
    run.add_argument("project")
    run.add_argument("--version", type=int)
    run.add_argument("--repo", type=Path)
    run.add_argument("--worktree", action="store_true")
    run.add_argument("--human-review", action="store_true",
                     help="Pause for approval after the standard plan and design handoffs")
    run.add_argument("--repairs", type=int, default=1)
    run.add_argument("--explore", choices=("codex", "pi", "claude", "opencode", "gemini", "agy", "grok"))
    run.add_argument("--verify", choices=("codex", "pi", "claude", "opencode", "gemini", "agy", "grok"))
    run.add_argument("--prompt", choices=("codex", "pi", "claude", "opencode", "gemini", "agy", "grok"))
    for phase in ("plan", "design", "implement", "review", "document"):
        run.add_argument(f"--{phase}", choices=("codex", "pi", "claude", "opencode", "gemini", "agy", "grok"))
    status = sub.add_parser("status", help="Show versions, approvals, linked run, and criterion evidence")
    status.add_argument("project")
    abandon = sub.add_parser("abandon-run", help="Abandon a paused factory sprint run")
    abandon.add_argument("project")
    abandon.add_argument("run_id")
    abandon.add_argument("--note", default="")


def _project(db, project):
    row = db.execute("SELECT * FROM factory_projects WHERE id=?", (project,)).fetchone()
    if row is None:
        raise ValueError(f"Unknown factory project {project}")
    return row


def dispatch_factory(db, args, home, create_recipe_run, run_history, snapshot, drive, render):
    action = args.factory_action
    if action == "create":
        repo = args.repo.resolve(strict=True)
        if not repo.is_dir():
            raise ValueError(f"Not a directory: {repo}")
        if home == repo or repo in home.parents:
            raise ValueError("Place TOOLBELT_HOME outside the factory project")
        brief = load_json(args.brief)
        validate_brief(brief)
        project = uuid.uuid4().hex[:12]
        with db:
            db.execute("INSERT INTO factory_projects(id,repo) VALUES(?,?)", (project, str(repo)))
            event(db, project, "brief", version=1, data=brief)
        print(project)
        return 0

    if action in ("revise-brief", "roadmap", "approve", "sprint", "start-sprint", "abandon-run"):
        # Serialize reads of current versions and approvals with their writes.
        db.execute("BEGIN IMMEDIATE")
    elif action == "status":
        db.execute("BEGIN")
    project_row = _project(db, args.project)
    project = args.project
    rows = history(db, project)
    if action == "revise-brief":
        _require_no_active_run(db, project, rows)
        brief = load_json(args.file)
        validate_brief(brief)
        version = (_latest_version(rows, "brief") or 0) + 1
        with db:
            event(db, project, "brief", version=version, data=brief)
        print(f"brief v{version} recorded")
        return 0
    if action == "roadmap":
        _require_no_active_run(db, project, rows)
        brief_event = _latest(rows, "brief")
        if not brief_event:
            raise ValueError("Factory project has no brief")
        roadmap = load_json(args.file)
        validate_roadmap(roadmap)
        version = (_latest_version(rows, "roadmap") or 0) + 1
        with db:
            event(db, project, "roadmap", version=version, brief_version=brief_event["version"],
                  approval_required=args.require_approval, proposal=roadmap)
        print(f"roadmap v{version} recorded" + ("; approval required" if args.require_approval else "; gate disabled"))
        return 0
    if action == "approve":
        roadmap = _latest(rows, "roadmap")
        brief = _latest(rows, "brief")
        if not roadmap or roadmap["version"] != args.version:
            raise ValueError("The requested roadmap version is not current")
        if not brief or roadmap["brief_version"] != brief["version"]:
            raise ValueError("The roadmap belongs to an older brief and cannot be approved")
        if not roadmap["approval_required"]:
            raise ValueError("Roadmap approval was not requested for this version")
        previous = next((entry for entry in reversed(rows)
                         if entry["type"] == "roadmap_approved" and entry["version"] == args.version), None)
        if previous:
            print(f"roadmap v{args.version} already approved")
            return 0
        with db:
            event(db, project, "roadmap_approved", version=args.version, note=args.note.strip())
        print(f"roadmap v{args.version} approved")
        return 0
    if action == "sprint":
        _require_no_active_run(db, project, rows)
        roadmap = _latest(rows, "roadmap")
        brief = _latest(rows, "brief")
        if not brief or not roadmap:
            raise ValueError("Create a brief and roadmap before a sprint")
        if roadmap["approval_required"] and not any(
                entry["type"] == "roadmap_approved" and entry["version"] == roadmap["version"]
                for entry in rows):
            raise ValueError(f"Roadmap v{roadmap['version']} awaits approval")
        proposal = load_json(args.file)
        spec = validate_sprint(proposal)
        if roadmap["brief_version"] != brief["version"]:
            raise ValueError("The roadmap belongs to an older brief; record a new roadmap version")
        version = (_latest_version(rows, "sprint") or 0) + 1
        with db:
            event(db, project, "sprint", version=version, brief_version=brief["version"],
                  roadmap_version=roadmap["version"], proposal=spec)
        print(f"sprint v{version} recorded with {len(spec['criteria'])} acceptance criteria")
        return 0
    if action == "start-sprint":
        sprint_event = _latest(rows, "sprint")
        roadmap = _latest(rows, "roadmap")
        brief = _latest(rows, "brief")
        if not sprint_event or not roadmap:
            raise ValueError("Create a roadmap and sprint before starting work")
        if args.version is not None and args.version != sprint_event["version"]:
            raise ValueError(f"Current sprint version is v{sprint_event['version']}")
        if sprint_event["roadmap_version"] != roadmap["version"]:
            raise ValueError("The sprint belongs to an older roadmap; record a new sprint version")
        if sprint_event["brief_version"] != brief["version"] or roadmap["brief_version"] != brief["version"]:
            raise ValueError("The roadmap or sprint belongs to an older brief; revise them before starting work")
        if roadmap["approval_required"] and not any(
                entry["type"] == "roadmap_approved" and entry["version"] == roadmap["version"]
                for entry in rows):
            raise ValueError(f"Roadmap v{roadmap['version']} awaits approval")
        existing = next((entry for entry in reversed(rows)
                         if entry["type"] == "sprint_run"
                         and entry["sprint_version"] == sprint_event["version"]), None)
        if existing:
            run_row = db.execute("SELECT phase FROM runs WHERE id=?", (existing["run_id"],)).fetchone()
            phase = run_row["phase"] if run_row else "unavailable"
            if phase == "completed":
                raise ValueError(f"Sprint v{sprint_event['version']} already completed as run "
                                 f"{existing['run_id']}; record a new sprint version to run it again")
            if phase == "abandoned":
                raise ValueError(f"Sprint v{sprint_event['version']} was abandoned as run "
                                 f"{existing['run_id']}; record a new sprint version to run it again")
            raise ValueError(f"Sprint v{sprint_event['version']} already has run {existing['run_id']} "
                             f"({phase}); resume that run")
        _require_no_active_run(db, project, rows)
        proposal = sprint_event["proposal"]
        criteria = proposal["criteria"]
        checks = [{"id": criterion["id"], "command": criterion["check"]} for criterion in criteria]
        story_lines = [f"{story['id']}: {story['title']}" for story in proposal["stories"]]
        request = (f"Sprint {sprint_event['version']}: {proposal['name']}\nGoal: {proposal['goal']}\n"
                   "Stories:\n- " + "\n- ".join(story_lines) +
                   "\nImplement the sprint stories and acceptance criteria.")
        criterion_text = [f"{case['id']} ({case['story_id']}): Given {case['given']}, "
                          f"when {case['when']}, then {case['then']}" for case in criteria]
        run_repo = args.repo or Path(project_row["repo"])
        if run_repo.resolve() != Path(project_row["repo"]).resolve():
            raise ValueError("Sprint checkout must match the factory project's checkout")
        create_args = argparse.Namespace(
            action="workflow", name="sdlc-design", source=None, request=request,
            criterion=criterion_text, repo=run_repo, worktree=args.worktree,
            check=checks[0]["command"], human_review=args.human_review,
            repairs=args.repairs, criterion_checks=checks, **{phase: getattr(args, phase) for phase in
                                      ("explore", "plan", "design", "implement", "verify", "review", "document", "prompt")})
        with ExitStack() as resources, db:
            run_id, worktree = create_recipe_run(db, create_args, home, resources)
            event(db, project, "sprint_run", sprint_version=sprint_event["version"], run_id=run_id)
        print(f"Run {run_id}", file=sys.stderr, flush=True)
        if worktree:
            print(f"Worktree {worktree['path']} ({worktree['branch']})", file=sys.stderr, flush=True)
        run_args = argparse.Namespace(action="run", id=run_id, repairs=args.repairs,
                                      result=None, harness=None,
                                      **{phase: getattr(args, phase) for phase in
                                         ("explore", "plan", "design", "implement", "verify", "review", "document", "prompt")})
        return drive(db, run_args, render, home, args.repairs)
    if action == "abandon-run":
        link = next((entry for entry in reversed(rows)
                     if entry["type"] == "sprint_run" and entry["run_id"] == args.run_id), None)
        if link is None:
            raise ValueError(f"Run {args.run_id} is not linked to factory project {project}")
        run_row = db.execute("SELECT phase FROM runs WHERE id=?", (args.run_id,)).fetchone()
        if run_row is None:
            raise ValueError(f"Linked run {args.run_id} is unavailable")
        phase = run_row["phase"]
        if phase == "completed":
            raise ValueError("A completed sprint run cannot be abandoned")
        if phase == "abandoned":
            print(f"Run {args.run_id} already abandoned")
            return 0
        active = _unfinished_invocations(run_history(db, args.run_id))
        if active:
            raise ValueError(f"Run {args.run_id} has an active harness invocation; wait for it to finish")
        changed = db.execute("UPDATE runs SET phase='abandoned' WHERE id=? AND phase=?",
                             (args.run_id, phase)).rowcount
        if not changed:
            raise ValueError("Run advanced while preparing abandonment; inspect its current status")
        db.execute("INSERT INTO events(task,kind,data) VALUES(?,?,?)",
                   (args.run_id, "abandoned", json.dumps({"phase": phase, "note": args.note.strip()})))
        event(db, project, "sprint_run_abandoned", run_id=args.run_id,
              sprint_version=link["sprint_version"], previous_phase=phase, note=args.note.strip())
        print(f"Run {args.run_id} abandoned")
        return 0
    if action == "status":
        brief = _latest(rows, "brief")
        roadmap = _latest(rows, "roadmap")
        roadmap_current = bool(roadmap and brief and roadmap["brief_version"] == brief["version"])
        approved = bool(roadmap_current and any(entry["type"] == "roadmap_approved"
                                        and entry["version"] == roadmap["version"] for entry in rows))
        sprint_event = _latest(rows, "sprint")
        sprint_current = bool(sprint_event and roadmap_current
                              and sprint_event["brief_version"] == brief["version"]
                              and sprint_event["roadmap_version"] == roadmap["version"])
        run_links = [entry for entry in rows if entry["type"] == "sprint_run"
                     and sprint_event and entry["sprint_version"] == sprint_event["version"]]
        current_run = None
        criterion_status = []
        if run_links:
            link = run_links[-1]
            run_row = db.execute("SELECT * FROM runs WHERE id=?", (link["run_id"],)).fetchone()
            if run_row:
                current_run = {"id": run_row["id"], "phase": run_row["phase"],
                               "status": run_row["phase"]}
                history_entries = run_history(db, run_row["id"])
                checks_by_id = {}
                latest_implementation = max((entry["id"] for entry in history_entries
                                             if entry["type"] == "handoff"
                                             and entry.get("phase") == "implement"), default=0)
                for entry in history_entries:
                    if entry["type"] == "checked" and entry.get("criterion_id"):
                        checks_by_id[entry["criterion_id"]] = entry
                try:
                    current_tree = snapshot(Path(run_row["repo"]))
                except (OSError, ValueError):
                    current_tree = None
                current_run["workspace_available"] = current_tree is not None
                for criterion in sprint_event["proposal"]["criteria"]:
                    evidence = checks_by_id.get(criterion["id"])
                    if not evidence:
                        status = "pending"
                    elif evidence["id"] < latest_implementation:
                        status = "stale"
                    elif current_tree is None or current_tree != evidence["after"]:
                        status = "stale"
                    elif evidence["before"] != evidence["after"] or not evidence["passed"]:
                        status = "fail"
                    else:
                        status = "pass"
                    criterion_status.append(dict(id=criterion["id"], story_id=criterion["story_id"],
                                                 status=status,
                                                 exit_code=evidence.get("exit_code") if evidence else None,
                                                 revision=evidence.get("after", {}).get("revision") if evidence else None,
                                                 log=evidence.get("log") if evidence else None))
        if sprint_event and not sprint_current:
            for criterion in criterion_status:
                criterion["status"] = "stale"
        complete_evidence = sprint_current and bool(criterion_status) and all(
            criterion["status"] == "pass" for criterion in criterion_status)
        sprint_result = ("abandoned" if current_run and current_run["phase"] == "abandoned" else
                         "pending" if not sprint_current or not complete_evidence or not current_run
                         or current_run["phase"] != "completed" else "incomplete")
        result = dict(schema_version=1, project=project, repo=project_row["repo"],
                      brief_version=brief["version"] if brief else None,
                      brief=None if not brief else brief["data"],
                      roadmap=None if not roadmap else dict(version=roadmap["version"],
                          approval_required=roadmap["approval_required"],
                          current=roadmap_current,
                          approved=approved if roadmap["approval_required"] and roadmap_current else None,
                          proposal=roadmap["proposal"]),
                      sprint=None if not sprint_event else dict(version=sprint_event["version"],
                          name=sprint_event["proposal"]["name"],
                          current=sprint_current,
                          stories=[story["id"] for story in sprint_event["proposal"]["stories"]],
                          proposal=sprint_event["proposal"],
                          result=sprint_result,
                          independent_spec_review="not_implemented_in_this_slice",
                          write_isolation="not_enforced_by_this_slice",
                          criteria=criterion_status or [dict(id=case["id"], story_id=case["story_id"],
                                                              status="pending", exit_code=None,
                                                              revision=None, log=None)
                                                       for case in sprint_event["proposal"]["criteria"]],
                          run=current_run),
                      history=rows)
        print(json.dumps(result, indent=2))
        return 0
    raise ValueError(f"Unknown factory action {action}")
