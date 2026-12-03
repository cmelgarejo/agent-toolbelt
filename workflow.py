"""Durable manual handoffs and an independent command gate."""
import argparse
from contextlib import redirect_stdout
import io
import tempfile
import hashlib
import json
import os
import sqlite3
import stat
import subprocess
import sys
import uuid
from pathlib import Path

from skill_config import load_phase_skills


HARNESSES = ("codex", "pi", "claude", "opencode", "gemini", "agy", "grok")


def snapshot(repo):
    def git(*args, check=True):
        return subprocess.run(["git", *args], cwd=repo, capture_output=True, check=check)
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
            inputs.add_argument("--result", type=Path)
            inputs.add_argument("--harness", choices=HARNESSES,
                                help="Run one phase and submit its structured handoff")
        else:
            sub.add_argument("--events", action="store_true")
            sub.add_argument("--log", type=int)
    auto = commands.add_parser("run", help="Run all pending phases of an existing run")
    auto.add_argument("id")
    for phase in HANDOFF_FIELDS:
        auto.add_argument(f"--{phase}", choices=HARNESSES)
    args = parser.parse_args()
    home = Path(os.environ.get("TOOLBELT_HOME", "~/.local/state/agent-toolbelt")).expanduser().resolve()
    try:
        home.mkdir(parents=True, exist_ok=True, mode=0o700)
        with sqlite3.connect(home / "runs.db") as db:
            db.row_factory = sqlite3.Row
            db.executescript("""
                CREATE TABLE IF NOT EXISTS runs(id TEXT PRIMARY KEY, request TEXT, criteria TEXT,
                    repo TEXT, baseline TEXT, command TEXT, new_project INTEGER, phase TEXT, turn INTEGER);
                CREATE TABLE IF NOT EXISTS events(id INTEGER PRIMARY KEY, task TEXT, kind TEXT,
                    timestamp TEXT DEFAULT CURRENT_TIMESTAMP, data TEXT);
                CREATE INDEX IF NOT EXISTS task_events ON events(task,id);
                CREATE TABLE IF NOT EXISTS logs(id INTEGER PRIMARY KEY, task TEXT, body TEXT);
            """)
            if args.action == "start" or getattr(args, "result", None):
                db.execute("BEGIN IMMEDIATE")
            if args.action == "run":
                while True:
                    with db:
                        code = dispatch(db, args, render, home)
                        phase = db.execute("SELECT phase FROM runs WHERE id=?", (args.id,)).fetchone()[0]
                    if code == 130:
                        return code
                    if code:
                        print(f"atb: verification failed; run returned to {phase}. "
                              f"See `atb status {args.id} --events`.", file=sys.stderr)
                        return code
                    if phase == "completed":
                        return 0
            return dispatch(db, args, render, home)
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
}


def project_harnesses(repo, args):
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
    return {phase: getattr(args, phase) or profile.get(phase) for phase in HANDOFF_FIELDS}


def handoff_details(result, phase):
    fields = HANDOFF_FIELDS[phase]
    if "schema_version" not in result:
        if (fields.keys() - {"verdict"}) & result.keys():
            raise ValueError("Structured handoffs require schema_version 1")
        return {}
    version = result["schema_version"]
    if type(version) is not int or version != 1:
        raise ValueError("Unsupported schema_version; expected 1")
    unknown = result.keys() - fields.keys() - {"schema_version", "attempt", "summary", "transcript"}
    if unknown:
        raise ValueError("Unexpected handoff fields: " + ", ".join(sorted(unknown)))
    details = {}
    if "transcript" in result and not isinstance(result["transcript"], str):
        raise ValueError("transcript must be a string")
    for name, example in fields.items():
        value = result.get(name)
        if isinstance(example, list):
            valid = isinstance(value, list) and len(value) <= 20 and all(
                isinstance(item, str) and item.strip() and len(item) <= 300 for item in value
            )
        else:
            valid = isinstance(value, str) and bool(value.strip()) and len(value) <= 1000
        if not valid:
            raise ValueError(f"Invalid {phase} handoff field: {name}")
        details[name] = value
    return {"schema_version": version, **details}


def handoff_context(history):
    latest = {}
    for entry in history:
        if entry["type"] == "handoff":
            latest[entry["phase"]] = entry
    return [{key: entry[key] for key in ("phase", "summary", "details", "log") if key in entry}
            for entry in (latest[phase] for phase in HANDOFF_FIELDS if phase in latest)]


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


def launch_harness(name, prompt, repo, phase):
    """Capture only the harness's final answer; keep diagnostics on stderr."""
    with tempfile.TemporaryDirectory(prefix="toolbelt-") as directory:
        output = Path(directory) / "handoff.json"
        if name == "codex":
            sandbox = "workspace-write" if phase == "implement" else "read-only"
            command = ["codex", "exec", "--sandbox", sandbox,
                       "--output-last-message", str(output), "-"]
        elif name == "pi":
            command = ["pi", "--print"]
        else:
            command = {
                "claude": ["claude", "-p", "--output-format", "text", prompt],
                "opencode": ["opencode", "run", "--format", "json", prompt],
                "gemini": ["gemini", "--output-format", "text", "-p", prompt],
                "agy": ["agy", "-p", prompt, "--output-format", "json"],
                "grok": ["grok", "-p", prompt],
            }[name]
            prompt = ""
        process = subprocess.run(command, cwd=repo, input=prompt, text=True,
                                 stdout=subprocess.PIPE, check=False)
        if process.returncode != 0:
            raise ValueError(f"{name} exited with code {process.returncode}")
        answer = output.read_text(encoding="utf-8") if name == "codex" else process.stdout
        if name == "opencode":
            answer = opencode_answer(answer)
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
        db.execute("INSERT INTO runs VALUES(?,?,?,?,?,?,?,'explore',1)",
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
    if expected_phase is not None and phase != expected_phase:
        raise ValueError(f"Run moved from {expected_phase} to {phase}; retry from its current phase")
    history = [dict(id=r["id"], type=r["kind"], timestamp=r["timestamp"], **json.loads(r["data"]))
               for r in db.execute("SELECT * FROM events WHERE task=? ORDER BY id", (task,))]
    if args.action == "status":
        if args.log is not None:
            log = db.execute("SELECT body FROM logs WHERE id=? AND task=?", (args.log, task)).fetchone()
            if log is None:
                raise ValueError("Unknown log")
            print(log[0])
        elif args.events:
            for item in history:
                print(json.dumps(dict(run=task, **item)))
        else:
            last_attempt = next((entry for entry in reversed(history)
                                 if entry["type"] in ("attempt_started", "attempt_finished")), None)
            latest = history[-1]
            stop_reason = latest.get("diagnostic")
            if latest["type"] == "attempt_started":
                stop_reason = "No outcome recorded. Confirm the harness has stopped before retrying."
            elif latest["type"] == "verified" and latest["next"] == "implement":
                stop_reason = "Verification failed. See the verified event for evidence."
            print(json.dumps(dict(dict(row), criteria=json.loads(row["criteria"]),
                                  baseline=json.loads(row["baseline"]), history=history,
                                  last_attempt=last_attempt, stop_reason=stop_reason), indent=2))
        return 0
    if phase == "completed":
        if getattr(args, "result", None) or getattr(args, "harness", None) or raw is not None:
            raise ValueError("Run already completed")
        print("completed")
        return 0
    if args.action == "run":
        harness = project_harnesses(row["repo"], args)[phase]
        if harness is None:
            raise ValueError(f"Set --{phase} or configure {phase} in .toolbelt-harnesses.json")
        resume = argparse.Namespace(action="resume", id=task, result=None, harness=harness)
        try:
            return dispatch(db, resume, render, home, expected_phase=phase)
        except (OSError, sqlite3.Error, ValueError, subprocess.SubprocessError) as error:
            raise ValueError(f"{phase} ({harness}): {error}") from error
    token = f"{task}/{turn}/{phase}"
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
        attempt = dict(invocation=uuid.uuid4().hex, attempt=token, phase=phase, harness=args.harness)
        with db:
            event(db, task, "attempt_started", **attempt,
                  skills=[dict(name=skill.name, sha256=skill.sha256,
                               **{"url" if skill.source.startswith("https://") else "path": skill.source})
                          for skill in skills])
        try:
            answer = launch_harness(args.harness, prompt.getvalue() + action + "\n", row["repo"], phase)
            db.execute("BEGIN IMMEDIATE")
            code = dispatch(db, args, render, home, raw=answer, expected_phase=phase)
            outcome = "verification_rejected" if code else "accepted"
            diagnostic = "Verification failed. See the verified event for evidence." if code else None
            event(db, task, "attempt_finished", **attempt, outcome=outcome, diagnostic=diagnostic)
        except (KeyboardInterrupt, OSError, sqlite3.Error, ValueError, subprocess.SubprocessError) as error:
            db.rollback()
            interrupted = isinstance(error, KeyboardInterrupt)
            with db:
                event(db, task, "attempt_finished", **attempt,
                      outcome="interrupted" if interrupted else "failed",
                      diagnostic="Interrupted by user" if interrupted else str(error)[:1000])
            if interrupted:
                print(f"atb: interrupted during {phase} ({args.harness})", file=sys.stderr)
                return 130
            raise
        return code
    if raw is None and not args.result:
        print(render(phase, row["request"]))
        if skills:
            print("Use these project skills within the phase rules. Preserve Toolbelt's JSON handoff format.")
            for skill in skills:
                print(f"\nProject skill {skill.name!r} ({skill.source}):")
                print(skill.text)
        context = handoff_context(history)
        if context:
            print("Previous phase evidence (JSON):", json.dumps(context))
        print("Criteria:", *json.loads(row["criteria"]), sep="\n- ")
        print("Repository:", row["repo"], "\nVerification command:", row["command"])
        if phase == "explore":
            print("Define a small verifiable slice." if row["new_project"] else
                  "Trace the affected entry point and record baseline behavior and test results.")
            print("Initial state:", row["baseline"])
        last_handoff = next((entry for entry in reversed(history)
                             if entry["type"] in ("handoff", "verified")), None)
        if phase == "implement":
            print("Inspect the current checkout for partial changes before editing.")
            if last_handoff and last_handoff["type"] == "verified":
                print("Previous check:", json.dumps(last_handoff))
        print("Return one JSON object without Markdown. Replace examples with evidence. "
              "Use empty arrays where there are no entries.")
        print("Return a JSON file:", json.dumps(dict(schema_version=1, attempt=token,
              summary="concise findings", **HANDOFF_FIELDS[phase])))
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
    details = handoff_details(result, phase)
    if args.harness and not details:
        raise ValueError(f"{args.harness} must return a versioned handoff")
    verdict = result.get("verdict")
    if phase == "verify" and verdict not in ("pass", "repair"):
        raise ValueError("Verify requires verdict pass or repair")
    log = db.execute("INSERT INTO logs(task,body) VALUES(?,?)", (task, raw)).lastrowid
    event(db, task, "handoff", attempt=token, phase=phase, summary=summary, log=log,
          **({"details": details} if details else {}))
    target = {"explore": "implement", "implement": "verify"}.get(phase)
    if phase == "verify":
        repo = Path(row["repo"])
        before = snapshot(repo)
        check = subprocess.run(row["command"], shell=True, cwd=repo, stdout=subprocess.PIPE,
                               stderr=subprocess.STDOUT)
        output = check.stdout.decode(errors="replace")
        after = snapshot(repo)
        log = db.execute("INSERT INTO logs(task,body) VALUES(?,?)", (task, output)).lastrowid
        passed = check.returncode == 0 and before == after and verdict == "pass"
        target = "completed" if passed else "implement"
        event(db, task, "verified", attempt=token, command=row["command"], exit_code=check.returncode,
              before=before, after=after, verdict=verdict, output_tail=output[-1500:], log=log, next=target)
    db.execute("UPDATE runs SET phase=?, turn=turn+1 WHERE id=?", (target, task))
    print(target)
    return int(phase == "verify" and target != "completed")
