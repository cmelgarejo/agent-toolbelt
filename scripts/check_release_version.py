#!/usr/bin/env python3
"""Fail closed unless this checkout is the release the workflow claims to publish."""

from pathlib import Path
import argparse
import os
import re
import subprocess
import tomllib

TAG_RE = re.compile(r"v(0|[1-9]\d*)\.(0|[1-9]\d*)\.(0|[1-9]\d*)$")
RC_RE = re.compile(r"(0|[1-9]\d*)\.(0|[1-9]\d*)\.(0|[1-9]\d*)rc(0|[1-9]\d*)$")
SHA_RE = re.compile(r"[0-9a-f]{40}")
LICENSE_NAMES = ("LICENSE", "LICENSE.txt", "LICENSE.md", "COPYING")


def expected_version(event, ref_name, dispatch_version):
    if event == "workflow_dispatch":
        if not RC_RE.fullmatch(dispatch_version or ""):
            raise ValueError("TestPyPI dispatch requires a unique X.Y.ZrcN version")
        return dispatch_version
    if event == "push":
        if not TAG_RE.fullmatch(ref_name or ""):
            raise ValueError("Production tags must look like vX.Y.Z with no prerelease suffix")
        return ref_name[1:]
    raise ValueError(f"Refusing to publish from event {event or '(unset)'}")


def require_sha(value):
    if not SHA_RE.fullmatch(value or ""):
        raise ValueError("revision must be a full 40-character lowercase commit SHA")
    return value


def project_version(root):
    with (Path(root) / "pyproject.toml").open("rb") as handle:
        return tomllib.load(handle)["project"]["version"]


def license_present(root):
    root = Path(root)
    return any((root / name).is_file() for name in LICENSE_NAMES)


def git_output(*args):
    result = subprocess.run(["git", *args], check=True, capture_output=True, text=True)
    return result.stdout.strip()


def require_ancestor(ancestor, descendant):
    result = subprocess.run(["git", "merge-base", "--is-ancestor", ancestor, descendant])
    if result.returncode != 0:
        raise SystemExit(f"{descendant} is not contained in {ancestor}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--destination", required=True, choices=("pypi", "testpypi"))
    parser.add_argument("--root", type=Path, default=Path.cwd())
    args = parser.parse_args()
    event = os.environ.get("GITHUB_EVENT_NAME", "")
    version = expected_version(event, os.environ.get("GITHUB_REF_NAME", ""),
                               os.environ.get("INPUT_VERSION", ""))
    recorded = project_version(args.root)
    if recorded != version:
        raise SystemExit(f"pyproject.toml version {recorded} does not match {version}")
    if not license_present(args.root):
        raise SystemExit(
            "Refusing to publish without a license file. "
            "The project owner must choose a license and add LICENSE before a public upload."
        )
    subprocess.run(["git", "fetch", "origin", "main"], check=True)
    head = git_output("rev-parse", "HEAD")
    if args.destination == "pypi":
        require_ancestor(head, "origin/main")
    else:
        revision = require_sha(os.environ.get("INPUT_REVISION", ""))
        if head != revision:
            raise SystemExit(f"HEAD {head} does not match the requested revision {revision}")
        require_ancestor("origin/main", head)
    print(f"release check passed for {args.destination} {version} at {head}")


if __name__ == "__main__":
    main()
