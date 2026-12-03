"""Load the Markdown skills selected for a workflow phase."""

import hashlib
from http.client import HTTPException
from pathlib import Path
from typing import NamedTuple
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, build_opener


DEFAULT_SOURCES = {
    "pstack": "https://raw.githubusercontent.com/backnotprop/pstack/"
              "0bd986baf1396abce4fdfbf9b9fad072c9ef1c5c/skills/poteto-mode/SKILL.md",
    "impeccable": "https://raw.githubusercontent.com/pbakaus/impeccable/"
                  "85d0df9e210df6e5f88db32fd44657a2e34ce9f8/.agents/skills/impeccable/SKILL.md",
    "caveman": "https://raw.githubusercontent.com/JuliusBrussee/caveman/"
               "41d4d9afb04a62a4ced3285326998b44895493b1/skills/caveman/SKILL.md",
}
DEFAULT_PHASE_SKILLS = {
    "explore": ["pstack"],
    "implement": ["impeccable", "caveman"],
    "verify": ["pstack"],
}
MAX_REMOTE_BYTES = 256 * 1024


class HTTPSRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        validate_url(newurl)
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def validate_url(url):
    parsed = urlsplit(url)
    if parsed.scheme != "https" or not parsed.hostname or parsed.username is not None:
        raise ValueError("Skill URLs must use HTTPS without credentials")


def read_remote(url):
    validate_url(url)
    with build_opener(HTTPSRedirect()).open(url, timeout=10) as response:
        if response.headers.get_content_type() in ("text/html", "application/xhtml+xml"):
            raise ValueError("Expected raw Markdown, received an HTML page")
        data = response.read(MAX_REMOTE_BYTES + 1)
    if len(data) > MAX_REMOTE_BYTES:
        raise ValueError("Remote skill exceeds 256 KiB")
    return data


class PhaseSkill(NamedTuple):
    name: str
    source: str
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

    use_defaults = config.get("default_skills", True)
    if not isinstance(use_defaults, bool):
        raise ValueError("atb.toml: default_skills must be true or false")
    overrides = config.get("skills", {})
    selections = config.get("phase_skills", {})
    if not isinstance(overrides, dict) or any(
        source is not False and (not isinstance(source, str) or not source.strip())
        for source in overrides.values()
    ):
        raise ValueError("atb.toml: [skills] entries must be Markdown paths, HTTPS URLs, or false")
    sources = {**(DEFAULT_SOURCES if use_defaults else {}), **overrides}
    if not isinstance(selections, dict) or any(
        key not in phases or not isinstance(names, list)
        or any(not isinstance(name, str) or name not in sources for name in names)
        or len(names) != len(set(names))
        for key, names in selections.items()
    ):
        raise ValueError("atb.toml: [phase_skills] must list distinct, declared skills for each phase")

    defaults = [name for name in DEFAULT_PHASE_SKILLS.get(phase, [])
                if use_defaults and name in sources]
    skills = []
    for name in selections.get(phase, defaults):
        source = sources[name]
        if source is False:
            continue
        try:
            if "://" in source:
                data = read_remote(source)
            else:
                path = (repo / Path(source).expanduser()).resolve()
                if path.suffix.lower() != ".md":
                    raise ValueError(f"Expected a Markdown file: {path}")
                data = path.read_bytes()
                source = str(path)
            content = data.decode("utf-8")
        except (OSError, ValueError, HTTPException) as error:
            raise ValueError(f"Cannot read skill {name!r}: {error}") from error
        if not content.strip():
            raise ValueError(f"Skill {name!r} is empty: {source}")
        skills.append(PhaseSkill(name, source, hashlib.sha256(data).hexdigest(), content))
    return skills
