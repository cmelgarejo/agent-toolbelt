"""Coordinate the reviewed GitHub PRs that deliver a feature."""

import argparse
from graphlib import CycleError, TopologicalSorter
import json
from pathlib import Path
import re
import subprocess
from tempfile import TemporaryDirectory

from publication import gh, github_repo
from run_worktree import git


SHA = re.compile(r"[a-f0-9]{40}")
PR_FIELDS = "baseRefName,headRefOid,isCrossRepository,mergeCommit,mergeStateStatus,state"


def load_feature(path):
    data = json.loads(path.read_text(encoding="utf-8"))
    if (not isinstance(data, dict) or not isinstance(data.get("base"), str)
            or not isinstance(data.get("check"), str) or not data["check"].strip()
            or not isinstance(data.get("tasks"), dict) or not data["tasks"]):
        raise ValueError("Feature requires a base branch, check command, and nonempty tasks object")
    tasks = data["tasks"]
    pull_requests = set()
    for name, task in tasks.items():
        if not re.fullmatch(r"[a-zA-Z0-9_-]+", name) or not isinstance(task, dict):
            raise ValueError(f"Invalid feature task {name!r}")
        deps = task.get("depends_on", [])
        if not isinstance(deps, list) or any(not isinstance(dep, str) or dep not in tasks for dep in deps):
            raise ValueError(f"{name}: depends_on must list task IDs from this feature")
        if "pr" in task or "head" in task:
            pr, head = task.get("pr"), task.get("head")
            if type(pr) is not int or pr < 1 or not isinstance(head, str) or not SHA.fullmatch(head):
                raise ValueError(f"{name}: register a positive PR number and its full reviewed head SHA")
            if pr in pull_requests:
                raise ValueError(f"{name}: PR #{pr} already belongs to another task")
            pull_requests.add(pr)
    try:
        ordered = tuple(TopologicalSorter({
            name: task.get("depends_on", []) for name, task in tasks.items()
        }).static_order())
    except CycleError as error:
        raise ValueError(f"Feature dependency cycle: {' -> '.join(error.args[1])}") from error
    return data["base"], data["check"], [(name, tasks[name]) for name in ordered]


def view_pr(repo, target, base, task):
    pr = task["pr"]
    view = json.loads(gh(repo, "pr", "view", str(pr), "--repo", target, "--json", PR_FIELDS))
    if view["baseRefName"] != base or view["isCrossRepository"]:
        raise ValueError(f"PR #{pr} must target {target}:{base} from the same repository")
    if view["headRefOid"] != task["head"]:
        raise ValueError(f"PR #{pr} head changed; review the new head before updating the manifest")
    return view


def includes(repo, target, ancestor, revision):
    if ancestor == revision:
        return True
    status = gh(repo, "api", f"repos/{target}/compare/{ancestor}...{revision}", "--jq", ".status")
    return status in ("ahead", "identical")


def record_merge(view, name, task, merged):
    commit = (view.get("mergeCommit") or {}).get("oid", "")
    if view["state"] != "MERGED" or not SHA.fullmatch(commit):
        raise ValueError(f"PR #{task['pr']} merge is not confirmed yet")
    merged[name] = commit
    print(f"{name}: merged PR #{task['pr']} at {commit}", flush=True)


def coordinate(repo, target, base, tasks, method):
    views = {name: view_pr(repo, target, base, task) for name, task in tasks if "pr" in task}
    merged = {}
    for name, task in tasks:
        view = views.get(name)
        deps = task.get("depends_on", [])
        waiting = [dep for dep in deps if dep not in merged]
        if waiting:
            if view and view["state"] == "MERGED":
                raise ValueError(f"{name}: merged while prerequisites remain unmerged: {', '.join(waiting)}")
            print(f"{name}: waiting for {', '.join(waiting)}", flush=True)
            continue
        if view is None:
            print(f"{name}: ready for development or PR registration", flush=True)
            continue
        missing = [dep for dep in deps if not includes(repo, target, merged[dep], task["head"])]
        if missing:
            message = f"{name}: reviewed head lacks prerequisite merges: {', '.join(missing)}"
            if view["state"] == "MERGED":
                raise ValueError(message)
            print(message, flush=True)
            continue
        if view["state"] == "MERGED":
            record_merge(view, name, task, merged)
            continue
        if view["state"] != "OPEN" or view["mergeStateStatus"] != "CLEAN":
            print(f"{name}: PR #{task['pr']} waiting ({view['state']}, {view['mergeStateStatus']})", flush=True)
            continue
        if method is None:
            print(f"{name}: PR #{task['pr']} ready to merge", flush=True)
            continue
        gh(repo, "pr", "merge", str(task["pr"]), "--repo", target,
           f"--{method}", "--match-head-commit", task["head"])
        updated = view_pr(repo, target, base, task)
        if updated["state"] == "OPEN":
            print(f"{name}: PR #{task['pr']} merge awaiting confirmation", flush=True)
            continue
        record_merge(updated, name, task, merged)
    return merged


def target_tip(repo, base):
    result = git(repo, "ls-remote", "--exit-code", "origin", f"refs/heads/{base}")
    revision, ref = result.split("\t", 1)
    if ref != f"refs/heads/{base}" or not SHA.fullmatch(revision):
        raise ValueError("Cannot identify a unique target branch revision")
    return revision


def check_integration(repo, base, check, merged):
    revision = target_tip(repo, base)
    git(repo, "fetch", "--no-tags", "--no-write-fetch-head", "origin", f"refs/heads/{base}")
    for commit in merged.values():
        if git(repo, "merge-base", commit, revision) != commit:
            raise ValueError(f"Target {revision} does not contain merge {commit}")

    with TemporaryDirectory(prefix="atb-feature-") as directory:
        checkout = Path(directory) / "checkout"
        git(repo, "worktree", "add", "--detach", str(checkout), revision)
        try:
            print(f"Integration check at {revision}: {check}", flush=True)
            result = subprocess.run(check, shell=True, cwd=checkout)
            print(f"Integration check exit code: {result.returncode}", flush=True)
        finally:
            git(repo, "worktree", "remove", "--force", str(checkout))
    if result.returncode:
        return 1
    if target_tip(repo, base) != revision:
        raise ValueError("Target advanced during the integration check; rerun against the current tip")
    print(f"Feature verified at {revision}")
    return 0


def run_feature(argv):
    parser = argparse.ArgumentParser(prog="atb feature", description=__doc__)
    parser.add_argument("action", choices=("status", "integrate"))
    parser.add_argument("manifest", type=Path, help="JSON feature plan")
    parser.add_argument("--repo", type=Path, default=Path.cwd())
    parser.add_argument("--merge", choices=("squash", "merge", "rebase"),
                        help="Authorize merging eligible PRs during integration")
    args = parser.parse_args(argv)
    if args.merge and args.action != "integrate":
        parser.error("--merge requires integrate")
    try:
        base, check, tasks = load_feature(args.manifest)
        git(args.repo, "check-ref-format", f"refs/heads/{base}")
        target = github_repo(git(args.repo, "remote", "get-url", "origin"))
        merged = coordinate(args.repo, target, base, tasks, args.merge)
        if args.action == "status":
            return 0
        if len(merged) != len(tasks):
            print("Integration pending until all feature PRs are merged.")
            return 1
        return check_integration(args.repo, base, check, merged)
    except (OSError, ValueError, subprocess.SubprocessError) as error:
        parser.exit(2, f"atb: {error}\n")
