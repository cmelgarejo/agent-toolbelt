"""Load the Markdown skills selected for a workflow phase."""

import hashlib
from pathlib import Path
from typing import NamedTuple


class PhaseSkill(NamedTuple):
    name: str
    path: Path
    sha256: str
    text: str


def load_phase_skills(repo, phase, phases):
    repo = Path(repo)
    config_path = repo / "atb.toml"
    try:
        config_file = config_path.open("rb")
    except FileNotFoundError:
        return []

    with config_file:
        try:
            import tomllib
        except ImportError as error:
            raise ValueError("Reading atb.toml requires Python 3.11 or later") from error
        try:
            config = tomllib.load(config_file)
        except (ValueError, UnicodeError) as error:
            raise ValueError(f"atb.toml: {error}") from error

    sources = config.get("skills", {})
    selections = config.get("phase_skills", {})
    if not isinstance(sources, dict) or any(
        not isinstance(path, str) or not path.strip() for path in sources.values()
    ):
        raise ValueError("atb.toml: [skills] must map skill names to Markdown paths")
    if not isinstance(selections, dict) or any(
        key not in phases or not isinstance(names, list)
        or any(not isinstance(name, str) or name not in sources for name in names)
        or len(names) != len(set(names))
        for key, names in selections.items()
    ):
        raise ValueError("atb.toml: [phase_skills] must list distinct, declared skills for each phase")

    skills = []
    for name in selections.get(phase, []):
        path = (repo / Path(sources[name]).expanduser()).resolve()
        if path.suffix.lower() != ".md":
            raise ValueError(f"Skill {name!r} must reference a Markdown file: {path}")
        try:
            data = path.read_bytes()
            content = data.decode("utf-8")
        except (OSError, UnicodeError) as error:
            raise ValueError(f"Cannot read skill {name!r}: {error}") from error
        if not content.strip():
            raise ValueError(f"Skill {name!r} is empty: {path}")
        skills.append(PhaseSkill(name, path, hashlib.sha256(data).hexdigest(), content))
    return skills
