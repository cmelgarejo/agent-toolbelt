"""Initialize project-local Agent Toolbelt configuration."""

import argparse
import difflib
import json
import math
import os
import re
import subprocess
import tomllib
from pathlib import Path

from skill_config import DEFAULT_CONFIG, validate_url
from external_process import run_external
from workflow import HANDOFF_FIELDS, HARNESSES

PHASES = tuple(HANDOFF_FIELDS)


def project_root(path):
    result = run_external(["git", "rev-parse", "--show-toplevel"], cwd=path,
                           capture_output=True)
    if result.returncode:
        raise ValueError(f"Not inside a Git checkout: {path}")
    root = os.fsdecode(result.stdout.removesuffix(b"\n"))
    return Path(root).resolve()


def parse_pair(value, label):
    if "=" not in value:
        raise ValueError(f"{label} must use NAME=VALUE")
    name, item = value.split("=", 1)
    if not name.strip() or not item.strip():
        raise ValueError(f"{label} must use nonempty NAME=VALUE")
    return name.strip(), item.strip()


def toml_value(value):
    return json.dumps(value, ensure_ascii=False)



def toml_equal(left, right):
    if isinstance(left, dict) and isinstance(right, dict):
        return (left.keys() == right.keys()
                and all(toml_equal(left[key], right[key]) for key in left))
    if isinstance(left, list) and isinstance(right, list):
        return (len(left) == len(right)
                and all(toml_equal(a, b) for a, b in zip(left, right)))
    if (isinstance(left, float) and isinstance(right, float)
            and math.isnan(left) and math.isnan(right)):
        return True
    return type(left) is type(right) and left == right

def _table_lines(lines, table):
    header = f"[{table}]"
    table_name = rf"""(?:{re.escape(table)}|"{re.escape(table)}"|'{re.escape(table)}')"""
    pattern = re.compile(rf"\s*\[\s*{table_name}\s*\]\s*(?:#.*)?$")
    starts = [i for i, line in enumerate(lines) if pattern.fullmatch(line)]
    if starts:
        start = starts[0]
        end = next((i for i in range(start + 1, len(lines))
                    if re.match(r"\s*\[.+\]\s*(?:#.*)?$", lines[i])), len(lines))
        return start, end
    if lines and lines[-1].strip():
        lines.append("")
    lines.extend([header])
    return len(lines) - 1, len(lines)


def set_value(text, table, key, value):
    newline = "\r\n" if "\r\n" in text else "\n"
    current = tomllib.loads(text)
    if isinstance(current.get(table), dict) and current[table].get(key, object()) == value:
        return text
    lines = text.splitlines()
    start, end = _table_lines(lines, table)
    found = None
    for i in range(start + 1, end):
        key_name = rf"""(?:{re.escape(key)}|"{re.escape(key)}"|'{re.escape(key)}')"""
        match = re.match(rf"^(\s*{key_name}\s*=)(.*)$", lines[i])
        if match:
            found = i
            break
    serialized = toml_value(value)
    if found is None:
        lines.insert(end, f"{key} = {serialized}")
    else:
        line = lines[found]
        match = re.match(rf"^(\s*{key_name}\s*=\s*)(.*)$", line)
        old = match.group(2)
        # A complete TOML assignment ends before its trailing comment. Ask
        # the parser so hashes in quoted strings stay part of the value.
        try:
            tomllib.loads(line)
        except tomllib.TOMLDecodeError:
            raise ValueError(f"Edit multiline value [{table}].{key} in the project file") from None
        comment = ""
        for marker in re.finditer("#", old):
            try:
                tomllib.loads(line[:match.start(2) + marker.start()])
            except tomllib.TOMLDecodeError:
                continue
            comment = old[marker.start():]
            break
        lines[found] = match.group(1) + serialized + ((" " + comment) if comment else "")
    return newline.join(lines) + newline


def _requested(args):
    checks = {}
    harnesses = {}
    skills = {}
    phase_skills = {}
    disable = set(args.disable_skill)
    for item in args.check:
        checks.update([parse_pair(item, "--check")])
    for item in args.harness:
        phase, harness = parse_pair(item, "--harness")
        harnesses[phase] = harness
    for item in args.skill:
        name, source = parse_pair(item, "--skill")
        skills[name] = source
    for item in args.phase_skill:
        if "=" not in item or not item.split("=", 1)[0].strip():
            raise ValueError("--phase-skill must use PHASE=NAME[,NAME]")
        phase, names = item.split("=", 1)
        phase = phase.strip()
        if names.strip() and any(not name.strip() for name in names.split(",")):
            raise ValueError("--phase-skill names cannot be empty; use PHASE= to clear the selection")
        phase_skills[phase] = [name.strip() for name in names.split(",") if name.strip()]
    return checks, harnesses, skills, phase_skills, disable


def _validate_config(config, path):
    allowed_check = {"test", "lint", "typecheck", "build"}
    if not isinstance(config.get("checks", {}), dict) or any(
            key not in allowed_check or not isinstance(value, str) or not value.strip()
            for key, value in config.get("checks", {}).items()):
        raise ValueError(f"{path}: [checks] must contain nonempty test, lint, typecheck, or build commands")
    if not isinstance(config.get("harnesses", {}), dict) or any(
            phase not in PHASES or harness not in HARNESSES
            for phase, harness in config.get("harnesses", {}).items()):
        raise ValueError(f"{path}: [harnesses] must map supported agent phases to harnesses")
    sources = config.get("skills", {})
    selections = config.get("phase_skills", {})
    if not isinstance(sources, dict) or any(
            source is not False and (not isinstance(source, str) or not source.strip())
            for source in sources.values()):
        raise ValueError(f"{path}: [skills] entries must be Markdown paths, HTTPS URLs, or false")
    if not isinstance(selections, dict) or any(
            phase not in PHASES or not isinstance(names, list)
            or any(not isinstance(name, str) or name not in sources for name in names)
            or len(names) != len(set(names)) for phase, names in selections.items()):
        raise ValueError(f"{path}: [phase_skills] must list distinct declared skills for each phase")


def _interactive(existing):
    print("Configure project defaults in atb.toml. Blank keeps the current value or skips.")
    checks = {}
    current = existing.get("checks", {})
    test = input(f"Test command [{current.get('test', '')}]: ").strip()
    if test:
        checks["test"] = test
    print("Available skills:", ", ".join(existing.get("skills", {})) or "none configured")
    if input("Customize other checks, harnesses or skills? [y/N] ").strip().lower() not in ("y", "yes"):
        return checks, {}, {}, {}
    print("Next: lint, typecheck and build commands; harness for each phase; "
          "then skills to add and phase assignments. Press Enter at any prompt to skip it.")
    for key, label in (("lint", "Lint command"),
                       ("typecheck", "Typecheck command"), ("build", "Build command")):
        answer = input(f"{label} [{current.get(key, '')}]: ").strip()
        if answer:
            checks[key] = answer
    harnesses = {}
    current = existing.get("harnesses", {})
    for phase in PHASES:
        answer = input(f"Harness for {phase} [{current.get(phase, '')}]: ").strip()
        if answer:
            harnesses[phase] = answer
    sources = dict(existing.get("skills", {}))
    selections = {key: list(value) for key, value in existing.get("phase_skills", {}).items()}
    new_sources = {}
    changed_selections = {}
    while True:
        answer = input("Add skill NAME=local-path-or-HTTPS-URL (use false to disable; blank to finish): ").strip()
        if not answer:
            break
        name, source = parse_pair(answer, "skill")
        sources[name] = source
        new_sources[name] = source
        phase = input(f"  Assign to phase ({', '.join(PHASES)}) or blank to skip: ").strip()
        if phase:
            if phase not in PHASES:
                raise ValueError(f"Unknown phase {phase!r}")
            selections.setdefault(phase, [])
            if name not in selections[phase]:
                selections[phase].append(name)
            changed_selections[phase] = list(selections[phase])
    for phase in PHASES:
        names = selections.get(phase, [])
        answer = input(f"Skills for {phase} ({', '.join(names) or 'none'}); enter names or '-' to disable all: ").strip()
        if answer == "-":
            changed_selections[phase] = []
        elif answer:
            names = [name.strip() for name in answer.split(",")]
            if len(names) != len(set(names)) or any(not name for name in names) or any(name not in sources for name in names):
                raise ValueError(f"Invalid skill selection for phase {phase!r}")
            changed_selections[phase] = names
    return checks, harnesses, new_sources, changed_selections


def run_init(argv=None):
    parser = argparse.ArgumentParser(prog="atb init", description=__doc__)
    parser.add_argument("--repo", type=Path, default=Path.cwd(), help="Checkout or subdirectory to configure")
    parser.add_argument("--check", action="append", default=[], metavar="NAME=COMMAND",
                        help="Set test, lint, typecheck, or build command (repeatable)")
    parser.add_argument("--harness", action="append", default=[], metavar="PHASE=HARNESS",
                        help="Set phase harness (repeatable)")
    parser.add_argument("--skill", action="append", default=[], metavar="NAME=SOURCE",
                        help="Add or update a Markdown skill path or HTTPS URL")
    parser.add_argument("--phase-skill", action="append", default=[], metavar="PHASE=NAME[,NAME]",
                        help="Select skills for a phase (repeatable)")
    parser.add_argument("--disable-skill", action="append", default=[], metavar="PHASE=NAME",
                        help="Disable one skill in a phase (repeatable)")
    parser.add_argument("--yes", action="store_true", help="Apply supplied options without prompting")
    args = parser.parse_args(argv)
    if not args.yes and any((args.check, args.harness, args.skill, args.phase_skill, args.disable_skill)):
        parser.error("--yes is required when passing configuration options")
    try:
        root = project_root(args.repo.resolve())
        path = root / "atb.toml"
        if path.exists():
            original = path.read_bytes()
            text = original.decode("utf-8")

        else:
            original = None
            text = DEFAULT_CONFIG.read_text(encoding="utf-8")
            # Default project assignments for the executed SDLC phases.
            for phase, names in (("plan", ["pstack"]), ("review", ["pstack"]), ("implement", ["caveman"])):
                text = set_value(text, "phase_skills", phase, names)
        try:
            existing = tomllib.loads(text)
        except tomllib.TOMLDecodeError as error:
            raise ValueError(f"{path}: {error}") from error
        _validate_config(existing, path)
        if original is not None and not args.yes:
            print(f"Found existing {path}. It will be preserved unless you choose to update it.")
            if input("Review and update its settings? [y/N] ").strip().lower() not in ("y", "yes"):
                print("Existing configuration left unchanged.")
                return 0
        if args.yes:
            checks, harnesses, skills, phase_skills, disabled = _requested(args)
        else:
            checks, harnesses, skills, phase_skills = _interactive(existing)
            disabled = set()
        for key, value in checks.items():
            if key not in ("test", "lint", "typecheck", "build") or not value.strip():
                raise ValueError(f"Invalid check {key!r}")
        for phase, harness in harnesses.items():
            if phase not in PHASES or harness not in HARNESSES:
                raise ValueError(f"Unsupported harness assignment {phase}={harness}")
        merged_skills = dict(existing.get("skills", {}))
        for name, source in skills.items():
            if not name.replace("_", "").replace("-", "").isalnum():
                raise ValueError(f"Invalid skill name {name!r}")
            if source != "false" and (not source.lower().endswith(".md") and "://" not in source):
                raise ValueError(f"Skill source must be a Markdown path or HTTPS URL: {source}")
            if "://" in source:
                validate_url(source)
            merged_skills[name] = False if source == "false" else source
        merged_phase = {key: list(value) for key, value in existing.get("phase_skills", {}).items()}
        for phase, names in phase_skills.items():
            if phase not in PHASES or len(names) != len(set(names)) or any(name not in merged_skills for name in names):
                raise ValueError(f"Invalid skill selection for phase {phase!r}")
            merged_phase[phase] = names
        disabled_by_phase = {}
        for item in disabled:
            phase, name = parse_pair(item, "--disable-skill")
            if phase not in PHASES:
                raise ValueError(f"Unknown phase {phase!r}")
            merged_phase[phase] = [skill for skill in merged_phase.get(phase, []) if skill != name]
            disabled_by_phase[phase] = True
        expected = dict(existing)
        if "checks" in existing or checks:
            expected["checks"] = {**existing.get("checks", {}), **checks}
        if "harnesses" in existing or harnesses:
            expected["harnesses"] = {**existing.get("harnesses", {}), **harnesses}
        if "skills" in existing or skills:
            expected["skills"] = merged_skills
        if "phase_skills" in existing or phase_skills or disabled_by_phase:
            expected["phase_skills"] = merged_phase
        _validate_config(expected, path)
        updated = text
        for table, values in (("checks", checks), ("harnesses", harnesses), ("skills", skills)):
            for key, value in values.items():
                updated = set_value(updated, table, key, value if table != "skills" else merged_skills[key])
        for phase, names in merged_phase.items():
            if phase in phase_skills or phase in disabled_by_phase:
                updated = set_value(updated, "phase_skills", phase, names)
        try:
            actual = tomllib.loads(updated)
        except (ImportError, ValueError) as error:
            raise ValueError(f"Proposed TOML is invalid: {error}") from error
        if not toml_equal(actual, expected):
            raise ValueError("Proposed TOML would alter or drop existing configuration; no changes written")
        if original is not None and updated.encode("utf-8") == original:
            print(f"No changes: {path}")
            return 0
        print(f"Proposed changes to {path}:")
        before = [] if original is None else text.splitlines(keepends=True)
        after = updated.splitlines(keepends=True)
        print("".join(difflib.unified_diff(before, after,
              fromfile="/dev/null" if original is None else "atb.toml",
              tofile=str(path) if original is None else "atb.toml (proposed)")), end="")
        if not args.yes and input("Write this configuration? [y/N] ").strip().lower() not in ("y", "yes"):
            print("Cancelled; no files changed.")
            return 0
        # Acquire the writer lock with exclusive creation, as Git does for
        # config updates. It doubles as the staging file for atomic replace.
        lock = path.with_name(path.name + ".lock")
        with lock.open("xb") as output:
            try:
                if path.is_symlink():
                    raise ValueError(f"Cannot replace a symlink: {path}")
                current = path.read_bytes() if path.exists() else None
                if current != original:
                    raise ValueError(f"{path} changed while initialization was in progress; no changes written")
                if original is not None:
                    os.chmod(lock, path.stat().st_mode & 0o777)
                output.write(updated.encode("utf-8"))
                output.flush()
                os.fsync(output.fileno())
                output.close()  # Windows requires a closed handle for rename.
                if (path.read_bytes() if path.exists() else None) != original or path.is_symlink():
                    raise ValueError(f"{path} changed while initialization was in progress; no changes written")
                os.replace(lock, path)
            except BaseException:
                output.close()
                lock.unlink(missing_ok=True)
                raise
        print(f"Initialized {path}")
        return 0
    except EOFError:
        print("Cancelled; no files changed.")
        return 0
    except KeyboardInterrupt:
        print("Cancelled; no files changed.")
        return 130
    except (OSError, UnicodeError, ValueError, subprocess.SubprocessError) as error:
        parser.exit(2, f"atb init: {error}\n")
