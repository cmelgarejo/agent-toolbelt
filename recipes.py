"""Built-in SDLC recipes and validation of project overrides."""

from pathlib import Path

from skill_config import read_config


RECIPES = {
    "prompt": ("prompt",),
    "scout": ("explore",),
    "plan": ("plan",),
    "build": ("implement",),
    "quality": ("quality",),
    "plan-build": ("plan", "implement"),
    "build-test": ("implement", "test"),
    "build-review": ("implement", "review"),
    "plan-build-test": ("plan", "implement", "test"),
    "plan-build-test-quality": ("plan", "implement", "test", "quality"),
    "document": ("document",),
    "sdlc-design": ("plan", "design", "implement", "test", "review", "document"),
    "sdlc": ("plan", "implement", "test", "review", "document"),
}

AGENT_PHASES = {
    "prompt": "Answer the request in the handoff. Inspect the checkout as needed.",
    "plan": "Inspect the checkout. Specify the changes, affected paths, and checks for the builder.",
    "design": "Propose the software or UI design, including alternatives, tradeoffs, and validation. Inspect the checkout without editing files.",
    "review": "Review the current changes against the criteria. Use repair for actionable defects.",
    "document": "Inspect the Git diff and phase evidence. For a clean checkout, inspect the requested revision or the latest commit. Return the documentation in the Markdown handoff field.",
}
COMMAND_PHASES = ("test", "quality")
QUALITY_CHECKS = ("lint", "typecheck", "build")


def resolve_recipe(repo, name, check, agent_phases):
    path = Path(repo) / "atb.toml"
    config = read_config(path) if path.exists() else {}
    recipes = config.get("workflows", {})
    if not isinstance(recipes, dict):
        raise ValueError("atb.toml: [workflows] must map names to phase lists")
    phases = recipes.get(name, RECIPES.get(name))
    if phases is None:
        raise ValueError(f"Unknown workflow {name!r}; see atb workflow --list")
    allowed = set(agent_phases) | set(COMMAND_PHASES)
    if (not isinstance(phases, (tuple, list)) or not phases
            or any(not isinstance(phase, str) or phase not in allowed for phase in phases)
            or len(set(phases)) != len(phases)):
        raise ValueError(f"Workflow {name!r} must list distinct, supported phases")

    checks = config.get("checks", {})
    if not isinstance(checks, dict) or any(
        key not in ("test", *QUALITY_CHECKS) or not isinstance(value, str) or not value.strip()
        for key, value in checks.items()
    ):
        raise ValueError("atb.toml: [checks] must contain nonempty test, lint, typecheck, or build commands")
    commands = {}
    if "test" in phases or "verify" in phases:
        command = check if check is not None else checks.get("test")
        if command is None:
            try:
                command = (Path(repo) / ".toolbelt-check").read_text().strip()
            except FileNotFoundError:
                pass
        if not command or not command.strip():
            raise ValueError("Configure [checks].test, .toolbelt-check, or --check for this workflow")
        commands["test"] = command
    if "quality" in phases:
        checks_for_quality = {key: checks[key] for key in QUALITY_CHECKS if key in checks}
        if not checks_for_quality:
            raise ValueError("Configure at least one of lint, typecheck, or build under [checks]")
        commands.update(checks_for_quality)
    return {"name": name, "phases": list(phases), "commands": commands}
