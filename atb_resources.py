"""Locate bundled data both in a source checkout and an installed wheel."""

from pathlib import Path


def resource_root() -> Path:
    bundled = Path(__file__).resolve().parent / "agent_toolbelt" / "resources"
    if (bundled / "atb.toml").is_file() and (bundled / "prompts" / "phase.md").is_file():
        return bundled
    return Path(__file__).resolve().parent
