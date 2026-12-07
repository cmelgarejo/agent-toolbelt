"""Coordinate the reviewed GitHub PRs that deliver a feature."""

import argparse
from graphlib import CycleError, TopologicalSorter
import json
from pathlib import Path
import re
import subprocess
from tempfile import TemporaryDirectory

from external_process import run_external
from publication import GitHubCommandError, gh, github_repo
from run_worktree import git


SHA = re.compile(r"[a-f0-9]{40}")
PR_FIELDS = "baseRefName,headRefOid,isCrossRepository,mergeCommit,mergeStateStatus,state"


class PRRegistrationMismatch(ValueError):
    """A PR no longer matches the feature manifest."""


def unique_fields(pairs):
    fields = {}
    for name, value in pairs:
        if name in fields:
            raise ValueError(f"Duplicate feature manifest key {name!r}")
        fields[name] = value
    return fields


def load_feature(path):
    data = json.loads(path.read_text(encoding="utf-8"), object_pairs_hook=unique_fields)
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
        raise PRRegistrationMismatch(f"PR #{pr} must target {target}:{base} from the same repository")
    if view["headRefOid"] != task["head"]:
        raise PRRegistrationMismatch(f"PR #{pr} head changed; review the new head before updating the manifest")
    return view


def includes(repo, target, ancestor, revision):
    if ancestor == revision:
        return True
    endpoint = f"repos/{target}/compare/{ancestor}...{revision}"
    try:
        response = gh(repo, "api", endpoint, "--include", "--jq", ".status")
    except GitHubCommandError as error:
        status_line = error.output.partition("\n")[0]
        if re.match(r"HTTP/\S+ 404(?: |$)", status_line):
            # A missing or unrelated commit cannot satisfy an ancestry check.
            return False
        raise
    comparison = response.rsplit("\n", 1)[-1]
    return comparison in ("ahead", "identical")


def merged_commit(view, task):
    commit = (view.get("mergeCommit") or {}).get("oid")
    if not commit:
        return
    if not SHA.fullmatch(commit):
        raise ValueError(f"PR #{task['pr']} returned an invalid merge commit")
    return commit


def coordinate(repo, target, base, tasks, base_revision):
    merged = {}
    statuses = []
    for name, task in tasks:
        deps = task.get("depends_on", [])
        waiting = [dep for dep in deps if dep not in merged]
        if waiting:
            statuses.append(f"{name}: waiting for {', '.join(waiting)}")
            continue
        if "pr" not in task:
            statuses.append(f"{name}: ready for development or PR registration")
            continue
        try:
            view = view_pr(repo, target, base, task)
        except PRRegistrationMismatch as error:
            statuses.append(f"{name}: blocked ({error})")
            continue
        missing = [dep for dep in deps if not includes(repo, target, merged[dep], task["head"])]
        if missing:
            statuses.append(f"{name}: blocked (reviewed head lacks prerequisite merges: {', '.join(missing)})")
            continue
        if view["state"] == "MERGED":
            commit = merged_commit(view, task)
            if commit is None:
                statuses.append(f"{name}: waiting for the merge commit for PR #{task['pr']}")
                continue
            if not includes(repo, target, commit, base_revision):
                statuses.append(f"{name}: merge {commit} is unverified at {base} {base_revision}")
                continue
            merged[name] = commit
            statuses.append(f"{name}: merged PR #{task['pr']} at {commit}")
            continue
        if view["state"] != "OPEN" or view["mergeStateStatus"] != "CLEAN":
            statuses.append(f"{name}: PR #{task['pr']} waiting ({view['state']}, {view['mergeStateStatus']})")
            continue
        statuses.append(f"{name}: PR #{task['pr']} ready to merge in GitHub")
    return merged, statuses


def target_tip(repo, base):
    ref = f"refs/heads/{base}"
    result = git(repo, "ls-remote", "--exit-code", "origin", ref)
    # Git matches the pattern against refname tails. Select the exact ref.
    matches = []
    for row in result.split("\n"):
        revision, _, advertised_ref = row.partition("\t")
        if advertised_ref == ref:
            matches.append(revision)
    if len(matches) != 1 or not SHA.fullmatch(matches[0]):
        raise ValueError(f"Cannot identify a unique revision for {ref}")
    return matches[0]


def check_integration(repo, base, check, revision):
    """Run the manifest check at the target SHA already validated by coordinate."""
    try:
        git(repo, "fetch", "--no-tags", "--no-write-fetch-head", "origin", revision)
    except ValueError:
        if target_tip(repo, base) != revision:
            raise ValueError("Target changed before the integration check; rerun against the current tip") from None
        raise

    with TemporaryDirectory(prefix="atb-feature-") as directory:
        checkout = Path(directory) / "checkout"
        git(repo, "worktree", "add", "--detach", str(checkout), revision)
        try:
            print(f"Integration check at {revision}: {check}", flush=True)
            result = run_external(check, shell=True, cwd=checkout)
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
    args = parser.parse_args(argv)
    try:
        base, check, tasks = load_feature(args.manifest)
        git(args.repo, "check-ref-format", f"refs/heads/{base}")
        target = github_repo(git(args.repo, "remote", "get-url", "origin"))
        revision = target_tip(args.repo, base)
        merged, statuses = coordinate(args.repo, target, base, tasks, revision)
        if target_tip(args.repo, base) != revision:
            print(f"{base} changed while checking feature PRs. Rerun against the current tip.")
            return 1
        print(f"Feature status at {base} {revision}", *statuses, sep="\n", flush=True)
        if args.action == "status":
            return 0
        if len(merged) != len(tasks):
            print("Integration pending until all feature PRs are verified in the target history.")
            return 1
        return check_integration(args.repo, base, check, revision)
    except (OSError, ValueError, subprocess.SubprocessError) as error:
        parser.exit(2, f"atb: {error}\n")
