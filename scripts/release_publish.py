#!/usr/bin/env python3
"""Drive TestPyPI and PyPI publishes through GitHub Actions (Trusted Publishing)."""

from __future__ import annotations

import argparse
import importlib.util
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = Path(__file__).resolve().parent

VERSION_LINE = re.compile(r'^version\s*=\s*"[^"]*"\s*$', re.MULTILINE)


def load_gate():
    spec = importlib.util.spec_from_file_location(
        "check_release_version", SCRIPTS / "check_release_version.py"
    )
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


GATE = load_gate()


def run(cmd: list[str], *, cwd: Path | None = None, dry_run: bool = False) -> str:
    printable = " ".join(cmd)
    if dry_run:
        print(f"dry-run: {printable}")
        return ""
    result = subprocess.run(
        cmd, cwd=cwd or ROOT, check=True, capture_output=True, text=True
    )
    if result.stdout:
        return result.stdout.strip()
    return ""


def require_tool(name: str) -> None:
    if subprocess.run(["which", name], capture_output=True).returncode != 0:
        raise SystemExit(f"required executable not found: {name}")


def require_clean_tree(dry_run: bool) -> None:
    status = run(["git", "status", "--porcelain"], dry_run=dry_run)
    if status and not dry_run:
        raise SystemExit("working tree is not clean; commit or stash before releasing")


def set_pyproject_version(version: str, *, dry_run: bool) -> None:
    path = ROOT / "pyproject.toml"
    text = path.read_text()
    new_text, count = VERSION_LINE.subn(f'version = "{version}"', text, count=1)
    if count != 1:
        raise SystemExit("could not update project.version in pyproject.toml")
    if dry_run:
        print(f"dry-run: would set pyproject.toml version to {version}")
        return
    path.write_text(new_text)


def changelog_has_version(version: str) -> bool:
    path = ROOT / "CHANGELOG.md"
    if not path.is_file():
        return False
    return f"## {version}" in path.read_text()


def git_sha(dry_run: bool) -> str:
    value = run(["git", "rev-parse", "HEAD"], dry_run=dry_run)
    return value or "0" * 40


def remote_repo(dry_run: bool) -> str:
    url = run(["git", "remote", "get-url", "origin"], dry_run=dry_run)
    if dry_run:
        return "OWNER/REPO"
    for pattern in (
        re.compile(r"github\.com[:/](?P<repo>[^/]+/[^/.]+)"),
        re.compile(r"git@github\.com:(?P<repo>[^/]+/[^/.]+)"),
    ):
        match = pattern.search(url)
        if match:
            return match.group("repo").removesuffix(".git")
    raise SystemExit(f"could not parse GitHub repo from origin URL: {url}")


def dispatch_testpypi(version: str, *, dry_run: bool, wait: bool) -> None:
    if not GATE.RC_RE.fullmatch(version):
        raise SystemExit("TestPyPI requires a version like X.Y.ZrcN")
    require_tool("git")
    require_tool("gh")
    require_clean_tree(dry_run)
    branch = f"release/testpypi-{version}"
    run(["git", "fetch", "origin", "main"], dry_run=dry_run)
    run(["git", "checkout", "-B", branch, "origin/main"], dry_run=dry_run)
    set_pyproject_version(version, dry_run=dry_run)
    if not dry_run:
        recorded = GATE.project_version(ROOT)
        if recorded != version:
            raise SystemExit(f"pyproject.toml version {recorded} does not match {version}")
    run(["git", "add", "pyproject.toml"], dry_run=dry_run)
    run(
        ["git", "commit", "-m", f"Bump version to {version} for TestPyPI validation."],
        dry_run=dry_run,
    )
    run(["git", "push", "-u", "origin", branch], dry_run=dry_run)
    sha = git_sha(dry_run)
    run(
        [
            "gh",
            "workflow",
            "run",
            "publish.yml",
            "-f",
            f"revision={sha}",
            "-f",
            f"version={version}",
        ],
        dry_run=dry_run,
    )
    repo = remote_repo(dry_run)
    print(f"TestPyPI publish dispatched for {version} at {sha} on branch {branch}")
    print(f"Approve environment testpypi if required: https://github.com/{repo}/actions/workflows/publish.yml")
    if wait and not dry_run:
        _watch_latest_publish(repo)
    if not dry_run:
        run(["git", "checkout", "main"], dry_run=False)


def require_run_id(run_id: str, workflow: str) -> str:
    value = (run_id or "").strip()
    if not value.isdigit():
        raise SystemExit(
            f"No workflow runs found for {workflow} in {repo_hint()}."
            " Trigger a publish or wait for CI, then retry `just watch-pypi-deploy`."
        )
    return value


def repo_hint() -> str:
    try:
        return remote_repo(dry_run=False)
    except SystemExit:
        return "this repository"


def latest_workflow_run_id(repo: str, workflow: str) -> str:
    run_id = run(
        [
            "gh",
            "run",
            "list",
            "--repo",
            repo,
            "--workflow",
            workflow,
            "--limit",
            "1",
            "--json",
            "databaseId",
            "-q",
            ".[0].databaseId",
        ],
        dry_run=False,
    )
    return require_run_id(run_id, workflow)


def watch_workflow(repo: str, workflow: str = "publish.yml") -> None:
    run_id = latest_workflow_run_id(repo, workflow)
    summary = run(
        [
            "gh",
            "run",
            "view",
            run_id,
            "--repo",
            repo,
            "--json",
            "displayTitle,status,url",
            "-q",
            '.displayTitle + " [" + .status + "]\\n" + .url',
        ],
        dry_run=False,
    )
    if summary:
        print(summary)
    print(
        "Watching workflow run (Node.js deprecation ANNOTATIONS are warnings, not failures)."
    )
    run(["gh", "run", "watch", run_id, "--repo", repo], dry_run=False)


def _watch_latest_publish(repo: str) -> None:
    watch_workflow(repo, "publish.yml")


def release_pypi(version: str, *, dry_run: bool, wait: bool, tag_only: bool) -> None:
    tag = f"v{version}"
    if not GATE.TAG_RE.fullmatch(tag):
        raise SystemExit("PyPI requires a final version vX.Y.Z with no prerelease suffix")
    require_tool("git")
    require_tool("gh")
    require_clean_tree(dry_run)
    run(["git", "fetch", "origin", "main"], dry_run=dry_run)
    run(["git", "checkout", "main"], dry_run=dry_run)
    run(["git", "pull", "--ff-only", "origin", "main"], dry_run=dry_run)
    if tag_only:
        recorded = GATE.project_version(ROOT)
        if recorded != version:
            raise SystemExit(
                f"pyproject.toml has {recorded}; tag-only mode requires {version}"
            )
    else:
        if not changelog_has_version(version):
            raise SystemExit(
                f"CHANGELOG.md needs a '## {version}' section before a production release"
            )
        set_pyproject_version(version, dry_run=dry_run)
        run(["git", "add", "pyproject.toml", "CHANGELOG.md"], dry_run=dry_run)
        run(
            ["git", "commit", "-m", f"Release {version} for PyPI and pipx installs."],
            dry_run=dry_run,
        )
        run(["git", "push", "origin", "main"], dry_run=dry_run)
    if not dry_run:
        recorded = GATE.project_version(ROOT)
        if recorded != version:
            raise SystemExit(f"pyproject.toml version {recorded} does not match {version}")
    run(["git", "tag", tag], dry_run=dry_run)
    run(["git", "push", "origin", tag], dry_run=dry_run)
    repo = remote_repo(dry_run)
    sha = git_sha(dry_run)
    print(f"PyPI publish triggered by tag {tag} at {sha}")
    print(f"Approve environment pypi if required: https://github.com/{repo}/actions/workflows/publish.yml")
    if wait and not dry_run:
        _watch_latest_publish(repo)


def cmd_preflight(_: argparse.Namespace) -> None:
    require_tool("python3")
    subprocess.run([sys.executable, "-m", "unittest", "test_release_check"], cwd=ROOT, check=True)
    subprocess.run([sys.executable, str(SCRIPTS / "verify_distributions.py")], cwd=ROOT, check=True)


def cmd_repo(args: argparse.Namespace) -> None:
    print(remote_repo(args.dry_run))


def cmd_watch(args: argparse.Namespace) -> None:
    require_tool("gh")
    repo = remote_repo(args.dry_run)
    if args.dry_run:
        print(f"dry-run: would watch {args.workflow} on {repo}")
        return
    watch_workflow(repo, args.workflow)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dry-run", action="store_true", help="Print planned git/gh steps only")
    parser.add_argument("--wait", action="store_true", help="Wait for the triggered Publish workflow")
    sub = parser.add_subparsers(dest="command", required=True)

    preflight = sub.add_parser("preflight", help="Run local release checks (no upload)")
    preflight.set_defaults(func=cmd_preflight)

    repo = sub.add_parser("repo", help="Print owner/repo for gh")
    repo.set_defaults(func=cmd_repo)

    watch = sub.add_parser("watch", help="Watch the latest run of a workflow file")
    watch.add_argument(
        "--workflow",
        default="publish.yml",
        help="Workflow file name (default: publish.yml)",
    )
    watch.set_defaults(func=cmd_watch)

    testpypi = sub.add_parser("testpypi", help="Push rc branch and dispatch TestPyPI")
    testpypi.add_argument("version")
    testpypi.set_defaults(func=lambda a: dispatch_testpypi(a.version, dry_run=a.dry_run, wait=a.wait))

    pypi = sub.add_parser("pypi", help="Bump main, push, and tag for PyPI")
    pypi.add_argument("version")
    pypi.set_defaults(
        func=lambda a: release_pypi(a.version, dry_run=a.dry_run, wait=a.wait, tag_only=False)
    )

    tag = sub.add_parser("pypi-tag", help="Tag vVERSION when main already has that version")
    tag.add_argument("version")
    tag.set_defaults(
        func=lambda a: release_pypi(a.version, dry_run=a.dry_run, wait=a.wait, tag_only=True)
    )

    args = parser.parse_args()
    args.func(args)


if __name__ == "__main__":
    main()