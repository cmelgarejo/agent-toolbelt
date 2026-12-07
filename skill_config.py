"""Load the Markdown skills selected for a workflow phase."""

import hashlib
from http.client import HTTPException
from pathlib import Path
from typing import NamedTuple
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, build_opener

from atb_resources import resource_root


DEFAULT_CONFIG = resource_root() / "atb.toml"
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


def read_config(path):
    try:
        import tomllib
    except ImportError as error:
        raise ValueError("Reading atb.toml requires Python 3.11 or later") from error
    try:
        with path.open("rb") as config_file:
            return tomllib.load(config_file)
    except ValueError as error:
        raise ValueError(f"{path}: {error}") from error


def load_phase_skills(repo, phase, phases):
    config_path = Path(repo) / "atb.toml"
    try:
        config = read_config(config_path)
    except FileNotFoundError:
        config_path = DEFAULT_CONFIG
        config = read_config(config_path)

    sources = config.get("skills", {})
    selections = config.get("phase_skills", {})
    if not isinstance(sources, dict) or any(
        source is not False and (not isinstance(source, str) or not source.strip())
        for source in sources.values()
    ):
        raise ValueError(f"{config_path}: [skills] entries must be Markdown paths, HTTPS URLs, or false")
    if not isinstance(selections, dict) or any(
        key not in phases or not isinstance(names, list)
        or any(not isinstance(name, str) or name not in sources for name in names)
        or len(names) != len(set(names))
        for key, names in selections.items()
    ):
        raise ValueError(f"{config_path}: [phase_skills] must list distinct, declared skills for each phase")

    skills = []
    for name in selections.get(phase, []):
        source = sources[name]
        if source is False:
            continue
        try:
            if "://" in source:
                data = read_remote(source)
            else:
                path = (config_path.parent / Path(source).expanduser()).resolve()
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
