"""Render a portable phase prompt or manage a persistent workflow."""
import argparse
import sys
from pathlib import Path
from atb_resources import resource_root

ROOT = resource_root()
PHASES = ("explore", "implement", "verify")


def render(phase, task, previous=None):
    parts = [(ROOT / "prompts/phase.md").read_text(),
             (ROOT / "skills" / phase / "SKILL.md").read_text(), "Task: " + task]
    if previous is not None:
        parts.append("Previous handoff: " + previous)
    return "\n".join(parts)


def main():
    if sys.argv[1:2] == ["--version"]:
        from importlib.metadata import PackageNotFoundError, version
        try:
            print(version("agent-toolbelt"))
        except PackageNotFoundError:
            print("atb: install the agent-toolbelt package to read its version", file=sys.stderr)
            return 1
        return 0
    if sys.argv[1:2] == ["init"]:
        from repo_init import run_init
        return run_init(sys.argv[2:])
    if sys.argv[1:2] == ["feature"]:
        from feature import run_feature
        return run_feature(sys.argv[2:])
    if len(sys.argv) > 1 and sys.argv[1] in ("start", "status", "resume", "run", "workflow", "sdlc", "report", "doctor", "pr", "runs", "pr-review", "watch", "tui", "approve", "factory", "archive", "restore", "trash", "serve"):
        from workflow import run
        return run(render)
    parser = argparse.ArgumentParser(prog="atb", description=__doc__,
        epilog="Persistent workflows: start, status, resume, run, workflow, sdlc, report, doctor, pr, runs, pr-review, watch, tui, approve, factory, archive, restore, trash, serve, feature. Project setup: init (use COMMAND --help). atb --version prints the installed distribution version.")
    parser.add_argument("phase", choices=PHASES)
    parser.add_argument("task")
    parser.add_argument("--handoff", type=Path)
    args = parser.parse_args()
    if args.phase != "explore" and not args.handoff:
        parser.error("This phase requires --handoff from the preceding phase")
    print(render(args.phase, args.task, args.handoff.read_text() if args.handoff else None))


if __name__ == "__main__":
    sys.exit(main())
