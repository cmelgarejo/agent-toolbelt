"""Prepare or publish a draft PR for a verified Toolbelt worktree."""

from contextlib import closing, contextmanager
import json
import os
from pathlib import Path
import re
import shutil
import sqlite3
from tempfile import TemporaryDirectory

from external_process import run_external
from reporting import render_pr_body
from run_worktree import git


def github_repo(url):
    match = re.fullmatch(
        r"(?:https://github\.com/|git@github\.com:|ssh://git@github\.com/)"
        r"([\w.-]+/[\w.-]+?)(?:\.git)?/?", url, flags=re.ASCII,
    )
    if not match:
        raise ValueError("Publication requires a GitHub origin using HTTPS or SSH")
    return match[1]


class GitHubCommandError(ValueError):
    """Keep the response available to callers that need its HTTP status."""

    def __init__(self, message, output):
        super().__init__(message)
        self.output = output


def gh(repo, *args):
    result = run_external(["gh", *args], cwd=repo, capture_output=True, text=True)
    if result.returncode:
        message = result.stderr.strip() or f"gh {args[0]} exited with code {result.returncode}"
        raise GitHubCommandError(message, result.stdout)
    return result.stdout.strip()


@contextmanager
def publication_lock(home, run_id):
    directory = home / "publication-locks"
    directory.mkdir(exist_ok=True)
    with closing(sqlite3.connect(directory / run_id, timeout=0)) as lock:
        try:
            lock.execute("BEGIN EXCLUSIVE")
        except sqlite3.OperationalError as error:
            if error.sqlite_errorcode == sqlite3.SQLITE_BUSY:
                raise ValueError(f"Run {run_id} is already being published") from error
            raise
        yield


def verified_base(run):
    if run["phase"] != "completed" or not run["recipe"] or run["recipe"]["name"] != "sdlc":
        raise ValueError("PR publication requires a completed SDLC run")
    if not run["worktree"] or Path(run["repo"]) != Path(run["worktree"]["path"]):
        raise ValueError("Run the SDLC with --worktree from the repository root before publishing")
    check = review = None
    for event in run["history"]:
        if event["type"] == "handoff" and event["phase"] == "implement":
            check = review = None
        elif event["type"] == "checked" and event["check"] == "test":
            check, review = event, None
        elif event["type"] == "handoff" and event["phase"] == "review":
            review = event
    if (not check or not check["passed"] or check["before"] != check["after"]
            or not review or review.get("details", {}).get("verdict") != "pass"):
        raise ValueError("PR publication requires a passing independent test followed by a passing review")
    return check["after"]


def verified_checkout(run, snapshot):
    expected = verified_base(run)
    repo = Path(run["repo"])
    branch = run["worktree"]["branch"]
    if (Path(git(repo, "rev-parse", "--show-toplevel")).resolve() != repo
            or branch != f"atb/{run['id']}" or git(repo, "branch", "--show-current") != branch):
        raise ValueError("The run must be on its original Toolbelt branch")
    actual = snapshot(repo)
    if actual["tree_sha256"] != expected["tree_sha256"]:
        raise ValueError("Checkout changed since verification. Restore the verified tree or run the SDLC again.")
    # Accept only a single commit stamped by this run after the verified revision.
    committed = actual["revision"] != expected["revision"]
    if committed:
        parents = git(repo, "show", "-s", "--format=%P", "HEAD").split()
        trailers = git(repo, "show", "-s", "--format=%(trailers:key=Toolbelt-Run,valueonly)", "HEAD")
        if parents != [expected["revision"]] or trailers != run["id"] or git(repo, "status", "--porcelain"):
            raise ValueError("Branch history changed since verification. Run the SDLC again before publishing.")
    return repo, branch, expected["revision"], committed


@contextmanager
def preview_revision(repo, base, committed, home):
    if committed:
        yield (base, git(repo, "rev-parse", "HEAD")), None
        return

    # Apply the same staging command as publication, with private Git storage.
    with TemporaryDirectory(prefix="atb-pr-preview-", dir=home) as directory:
        private = Path(directory)
        index = repo / git(repo, "rev-parse", "--git-path", "index")
        objects = (repo / git(repo, "rev-parse", "--git-path", "objects")).resolve()
        if index.exists():
            shutil.copyfile(index, private / "index")
        (private / "objects").mkdir()
        env = os.environ.copy()
        alternates = [json.dumps(str(objects), ensure_ascii=False)]
        if env.get("GIT_ALTERNATE_OBJECT_DIRECTORIES"):
            alternates.append(env["GIT_ALTERNATE_OBJECT_DIRECTORIES"])
        env.update(GIT_INDEX_FILE=str(private / "index"),
                   GIT_OBJECT_DIRECTORY=str(private / "objects"),
                   GIT_ALTERNATE_OBJECT_DIRECTORIES=os.pathsep.join(alternates))
        git(repo, "-c", "core.splitIndex=false", "add", "-A", "--", ".", env=env)
        yield ("--cached", base), env


def pr_body(run, repo, revisions, env=None):
    paths = git(repo, "diff", "--ignore-submodules=none", "--name-only", "--no-renames", "-z",
                *revisions, "--", raw=True, env=env)
    return render_pr_body(run, sorted(set(os.fsdecode(paths).split("\0")) - {""}))


def existing_pr(repo, target, branch, base, commit):
    rows = json.loads(gh(repo, "pr", "list", "--repo", target, "--head", branch,
                         "--base", base, "--state", "all", "--json",
                         "url,isCrossRepository,headRefName,headRefOid"))
    for row in rows:
        if not row["isCrossRepository"] and row["headRefName"] == branch:
            if not commit or row["headRefOid"] != commit:
                raise ValueError("An existing PR uses the run branch with a different commit")
            return row["url"]
    return None


def run_pr(run, args, home, snapshot, record_commit, record_pr):
    if not args.publish:
        repo, branch, base_revision, committed = verified_checkout(run, snapshot)
        with preview_revision(repo, base_revision, committed, home) as (revisions, env):
            body = pr_body(run, repo, revisions, env)
            diff = git(repo, "diff", "--no-ext-diff", "--no-textconv", "--ignore-submodules=none",
                       *revisions, "--", raw=True, env=env).decode("utf-8", errors="replace").strip("\n")
        print(f"# Draft PR preview\n\nBase branch: `{args.base}`\nHead branch: `{branch}`\n")
        print(body)
        if diff:
            fence = "`" * max(3, 1 + max((len(part) for part in re.findall(r"`+", diff)), default=0))
            print(f"\n## Diff\n\n{fence}diff\n{diff}\n{fence}")
        else:
            print("\nNo changes to publish.")
        return 0

    with publication_lock(home, run["id"]):
        repo, branch, base_revision, committed = verified_checkout(run, snapshot)
        git(repo, "check-ref-format", f"refs/heads/{args.base}")
        if args.base == branch or args.base.startswith("-"):
            raise ValueError("Choose a base branch different from the run branch")
        target = github_repo(git(repo, "remote", "get-url", "origin"))
        push_urls = git(repo, "remote", "get-url", "--push", "--all", "origin").splitlines()
        if len(push_urls) != 1 or github_repo(push_urls[0]).lower() != target.lower():
            raise ValueError("Origin must have one push URL pointing to the same GitHub repository")
        commit = git(repo, "rev-parse", "HEAD") if committed else None
        url = existing_pr(repo, target, branch, args.base, commit)
        if url:
            record_commit(commit, target, branch)
            record_pr(url)
            print(url)
            return 0

        title = run["request"].strip().splitlines()[0][:72]
        if not committed:
            git(repo, "add", "-A", "--", ".")
            if not git(repo, "diff", "--cached", "--ignore-submodules=none", "--name-only",
                       base_revision, "--"):
                raise ValueError("The verified run has no changes to publish")
            verified_checkout(run, snapshot)
            git(repo, "commit", "-m", title, "-m", f"Toolbelt-Run: {run['id']}")
        verified_checkout(run, snapshot)
        commit = git(repo, "rev-parse", "HEAD")
        with TemporaryDirectory(prefix="atb-pr-") as directory:
            body = Path(directory) / "body.md"
            body.write_text(pr_body(run, repo, (base_revision, commit)) + "\n", encoding="utf-8")
            record_commit(commit, target, branch)
            git(repo, "push", "--", "origin", f"{commit}:refs/heads/{branch}")
            try:
                url = gh(repo, "pr", "create", "--draft", "--repo", target, "--base", args.base,
                         "--head", branch, "--title", title, "--body-file", str(body))
            except ValueError:
                url = existing_pr(repo, target, branch, args.base, commit)
                if not url:
                    raise
        record_pr(url)
        print(url)
    return 0
