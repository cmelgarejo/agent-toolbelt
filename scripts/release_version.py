"""Semantic version helpers for release automation."""

from __future__ import annotations

import re

FINAL_VERSION = re.compile(r"^(0|[1-9]\d*)\.(0|[1-9]\d*)\.(0|[1-9]\d*)$")
TAG_VERSION = re.compile(r"^v(0|[1-9]\d*)\.(0|[1-9]\d*)\.(0|[1-9]\d*)$")


def parse_final(version: str) -> tuple[int, int, int]:
    match = FINAL_VERSION.fullmatch(version or "")
    if not match:
        raise ValueError(f"not a final version X.Y.Z: {version!r}")
    return int(match.group(1)), int(match.group(2)), int(match.group(3))


def bump(current: str, part: str) -> str:
    major, minor, patch = parse_final(current)
    if part == "patch":
        patch += 1
    elif part == "minor":
        minor += 1
        patch = 0
    elif part == "major":
        major += 1
        minor = 0
        patch = 0
    else:
        raise ValueError(f"unknown bump {part!r}; use patch, minor, or major")
    return f"{major}.{minor}.{patch}"


def resolve_target(spec: str, current: str) -> str:
    if spec in ("patch", "minor", "major"):
        return bump(current, spec)
    if FINAL_VERSION.fullmatch(spec):
        return spec
    raise ValueError(f"expected patch, minor, major, or X.Y.Z, got {spec!r}")


def tag_name(version: str) -> str:
    parse_final(version)
    return f"v{version}"


def compare(a: str, b: str) -> int:
    pa, pb = parse_final(a), parse_final(b)
    return (pa > pb) - (pa < pb)