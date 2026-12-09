#!/usr/bin/env python3
"""Drive TestPyPI and PyPI publishes through GitHub Actions (Trusted Publishing)."""

from __future__ import annotations

import argparse
import importlib.util
import json
import re
import subprocess
import sys
import time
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


def load_release_version():
    spec = importlib.util.spec_from_file_location(
        "release_version", SCRIPTS / "release_version.py"
    )
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


RV = load_release_version()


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


def prepend_changelog(version: str, body: str, *, dry_run: bool) -> None:
    path = ROOT / "CHANGELOG.md"
    text = path.read_text(encoding="utf-8") if path.is_file() else "# Changelog\n\n"
    if f"## {version}" in text:
        raise SystemExit(f"CHANGELOG.md already contains ## {version}")
    block = f"## {version}\n\n{body.strip()}\n\n"
    marker = "# Changelog\n\n"
    if marker in text:
        text = text.replace(marker, f"{marker}{block}", 1)
    else:
        text = f"# Changelog\n\n{block}{text}"
    if dry_run:
        print(f"dry-run: would prepend CHANGELOG ## {version}")
        return
    path.write_text(text, encoding="utf-8")


def changelog_from_git(since_ref: str, *, dry_run: bool) -> str:
    if dry_run:
        return "- (dry-run) commits since last tag"
    lines = run(
        ["git", "log", f"{since_ref}..HEAD", "--pretty=format:- %s"],
        dry_run=False,
    ).splitlines()
    return "\n".join(lines) if lines else "- Maintenance release."


def latest_production_tag(*, dry_run: bool) -> str | None:
    if dry_run:
        return "v0.1.0"
    tags = [line.strip() for line in run(["git", "tag", "-l", "v*"], dry_run=False).splitlines()]
    best = None
    for tag in tags:
        match = RV.TAG_VERSION.fullmatch(tag)
        if not match:
            continue
        version = f"{match.group(1)}.{match.group(2)}.{match.group(3)}"
        if best is None or RV.compare(version, best) > 0:
            best = version
    return f"v{best}" if best else None


def sync_main(*, dry_run: bool) -> None:
    run(["git", "fetch", "origin", "main"], dry_run=dry_run)
    run(["git", "checkout", "main"], dry_run=dry_run)
    run(["git", "pull", "--ff-only", "origin", "main"], dry_run=dry_run)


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


def dispatch_testpypi(version: str, *, dry_run: bool, wait: bool) -> str | None:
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
    run_id = None
    if not dry_run:
        run_id = dispatch_publish_run_id(repo, dry_run=False)
    print(f"TestPyPI publish dispatched for {version} at {sha} on branch {branch}")
    print(f"Approve environment testpypi if required: https://github.com/{repo}/actions/workflows/publish.yml")
    if wait and not dry_run:
        _watch_latest_publish(repo)
    if not dry_run:
        run(["git", "checkout", "main"], dry_run=False)
    return run_id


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


def gh_api_json(method: str, endpoint: str, payload: dict | None = None, *, dry_run: bool) -> object:
    if payload is not None:
        if dry_run:
            print(f"dry-run: gh api {method} {endpoint} {json.dumps(payload)}")
            return payload
        cmd = ["gh", "api", "--method", method, endpoint, "--input", "-"]
        body = json.dumps(payload)
        proc = subprocess.run(
            cmd,
            input=body,
            text=True,
            capture_output=True,
            cwd=ROOT,
        )
        if proc.returncode != 0:
            detail = (proc.stderr or proc.stdout or "").strip()
            raise SystemExit(f"gh api {method} {endpoint} failed: {detail}")
        return json.loads(proc.stdout) if proc.stdout.strip() else {}
    if dry_run:
        print(f"dry-run: gh api {method} {endpoint}")
        return []
    cmd = ["gh", "api", endpoint] if method == "GET" else ["gh", "api", "--method", method, endpoint]
    out = run(cmd, dry_run=False)
    return json.loads(out) if out else []


def approve_environment(repo: str, run_id: str, environment: str, *, dry_run: bool) -> bool:
    pending = gh_api_json("GET", f"repos/{repo}/actions/runs/{run_id}/pending_deployments", dry_run=dry_run)
    if dry_run:
        return True
    for item in pending:
        name = item.get("environment", {}).get("name")
        if name != environment:
            continue
        if not item.get("current_user_can_approve"):
            print(f"cannot approve environment {environment}; waiting for a reviewer")
            return False
        env_id = item["environment"]["id"]
        gh_api_json(
            "POST",
            f"repos/{repo}/actions/runs/{run_id}/pending_deployments",
            {
                "environment_ids": [env_id],
                "state": "approved",
                "comment": f"Approve {environment} release via release_publish ship",
            },
            dry_run=False,
        )
        print(f"approved environment {environment} for run {run_id}")
        return True
    return False


def dispatch_publish_run_id(repo: str, *, dry_run: bool, attempts: int = 18) -> str:
    """Return the newest publish.yml run id (appears shortly after workflow_dispatch)."""
    return publish_run_id(repo, dry_run=dry_run, attempts=attempts)


def publish_run_id(repo: str, *, dry_run: bool, attempts: int = 12) -> str:
    for _ in range(attempts):
        run_id = run(
            [
                "gh",
                "run",
                "list",
                "--repo",
                repo,
                "--workflow",
                "publish.yml",
                "--limit",
                "1",
                "--json",
                "databaseId",
                "-q",
                ".[0].databaseId",
            ],
            dry_run=dry_run,
        )
        if run_id and run_id.strip().isdigit():
            return run_id.strip()
        if not dry_run:
            time.sleep(5)
    return require_run_id("", "publish.yml")


def wait_for_publish_run(
    repo: str,
    environment: str,
    *,
    dry_run: bool,
    approve: bool,
    run_id: str | None = None,
) -> None:
    if dry_run:
        print(f"dry-run: would wait for publish.yml and approve environment {environment}")
        return
    run_id = run_id or publish_run_id(repo, dry_run=False)
    deadline = time.time() + 3600
    approved_once = False
    while time.time() < deadline:
        payload = json.loads(
            run(
                [
                    "gh",
                    "run",
                    "view",
                    run_id,
                    "--repo",
                    repo,
                    "--json",
                    "status,conclusion",
                ],
                dry_run=False,
            )
        )
        status = payload.get("status", "")
        conclusion = payload.get("conclusion")
        if status == "completed":
            if conclusion != "success":
                raise SystemExit(f"publish workflow {run_id} finished with {conclusion}")
            return
        if approve and status == "waiting" and not approved_once:
            if approve_environment(repo, run_id, environment, dry_run=False):
                approved_once = True
        time.sleep(8)
    raise SystemExit(f"timed out waiting for publish run {run_id}")


def open_release_pr(version: str, *, dry_run: bool, auto_merge: bool) -> str:
    branch = f"release/{version}"
    run(["git", "checkout", "-b", branch], dry_run=dry_run)
    set_pyproject_version(version, dry_run=dry_run)
    since = latest_production_tag(dry_run=dry_run) or "origin/main"
    notes = changelog_from_git(since, dry_run=dry_run)
    prepend_changelog(version, notes, dry_run=dry_run)
    run(["git", "add", "pyproject.toml", "CHANGELOG.md"], dry_run=dry_run)
    run(
        ["git", "commit", "-m", f"Release {version} for PyPI and pipx installs."],
        dry_run=dry_run,
    )
    run(["git", "push", "-u", "origin", branch], dry_run=dry_run)
    if dry_run:
        return "0"
    pr_url = run(
        [
            "gh",
            "pr",
            "create",
            "--base",
            "main",
            "--head",
            branch,
            "--title",
            f"Release {version}",
            "--body",
            f"Automated release PR for `{version}`.\n\n"
            "Merging updates `pyproject.toml` and `CHANGELOG.md` on `main`. "
            f"Tag `v{version}` is created after merge for PyPI.",
        ],
        dry_run=False,
    )
    pr_number = pr_url.rstrip("/").split("/")[-1]
    if not pr_number.isdigit():
        pr_number = run(
            ["gh", "pr", "list", "--head", branch, "--json", "number", "-q", ".[0].number"],
            dry_run=False,
        )
    if auto_merge:
        run(
            [
                "gh",
                "pr",
                "merge",
                pr_number,
                "--squash",
                "--auto",
                "--delete-branch",
            ],
            dry_run=False,
        )
    else:
        print(f"open release PR: {pr_url}")
    return pr_number


def wait_pr_merged(pr_number: str, *, dry_run: bool, timeout: int = 3600) -> None:
    if dry_run:
        print(f"dry-run: would wait for PR #{pr_number} to merge")
        return
    deadline = time.time() + timeout
    while time.time() < deadline:
        state = run(
            ["gh", "pr", "view", pr_number, "--json", "state", "-q", ".state"],
            dry_run=False,
        )
        if state == "MERGED":
            return
        if state == "CLOSED":
            raise SystemExit(f"PR #{pr_number} closed without merging")
        time.sleep(15)
    raise SystemExit(f"timed out waiting for PR #{pr_number} to merge")


def ship_release(
    version_spec: str,
    *,
    dry_run: bool,
    skip_testpypi: bool,
    auto_merge: bool,
    auto_approve: bool,
    wait: bool,
) -> None:
    require_tool("git")
    require_tool("gh")
    require_clean_tree(dry_run)
    sync_main(dry_run=dry_run)
    current = GATE.project_version(ROOT)
    try:
        version = RV.resolve_target(version_spec, current)
    except ValueError as exc:
        raise SystemExit(str(exc)) from exc
    if RV.compare(version, current) <= 0:
        raise SystemExit(f"target version {version} must be greater than pyproject {current}")
    repo = remote_repo(dry_run)
    rc = f"{version}rc1"
    print(f"shipping {version} (from {current}); testpypi rc={rc}")

    if not skip_testpypi:
        testpypi_run_id = dispatch_testpypi(rc, dry_run=dry_run, wait=False)
        if wait and not dry_run:
            wait_for_publish_run(
                repo,
                "testpypi",
                dry_run=False,
                approve=auto_approve,
                run_id=testpypi_run_id,
            )

    sync_main(dry_run=dry_run)
    pr_number = open_release_pr(version, dry_run=dry_run, auto_merge=auto_merge)
    if auto_merge:
        wait_pr_merged(pr_number, dry_run=dry_run)
    elif not dry_run:
        print(f"merge PR #{pr_number} on GitHub, then run: just pypi-tag {version}")
        return

    sync_main(dry_run=dry_run)
    release_pypi(version, dry_run=dry_run, wait=False, tag_only=True)
    if wait and not dry_run:
        wait_for_publish_run(
            repo,
            "pypi",
            dry_run=False,
            approve=auto_approve,
            run_id=publish_run_id(repo, dry_run=False),
        )
    print(f"release {version} complete; verify https://pypi.org/project/agent-toolbelt/{version}/")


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

    ship = sub.add_parser(
        "ship",
        help="TestPyPI rc, release PR with auto changelog, merge, tag, and PyPI",
    )
    ship.add_argument(
        "version_spec",
        help="patch, minor, major, or an explicit X.Y.Z greater than pyproject.toml",
    )
    ship.add_argument("--skip-testpypi", action="store_true")
    ship.add_argument(
        "--no-auto-merge",
        action="store_true",
        help="Open the release PR but do not enable auto-merge",
    )
    ship.add_argument(
        "--no-approve",
        action="store_true",
        help="Do not approve testpypi/pypi environments via gh (wait for manual approval)",
    )
    ship.set_defaults(
        func=lambda a: ship_release(
            a.version_spec,
            dry_run=a.dry_run,
            skip_testpypi=a.skip_testpypi,
            auto_merge=not a.no_auto_merge,
            auto_approve=not a.no_approve,
            wait=a.wait,
        )
    )

    args = parser.parse_args()
    args.func(args)


if __name__ == "__main__":
    main()