"""Create a Git worktree for a single run."""

from contextlib import contextmanager
from pathlib import Path
import subprocess


def git(repo, *args, env=None):
    result = subprocess.run(["git", *args], cwd=repo, capture_output=True, text=True, env=env)
    if result.returncode:
        raise ValueError(result.stderr.strip() or f"git {args[0]} exited {result.returncode}")
    return result.stdout.rstrip("\n")


@contextmanager
def isolated_checkout(repo, home, task):
    root = Path(git(repo, "rev-parse", "--show-toplevel")).resolve()
    if home == root or root in home.parents:
        raise ValueError("Place TOOLBELT_HOME outside the target repository")
    revision = git(root, "rev-parse", "--verify", "HEAD")
    destination = home / "worktrees" / task
    destination.parent.mkdir(exist_ok=True)
    branch = f"atb/{task}"
    git(root, "worktree", "add", "-b", branch, str(destination), revision)
    try:
        yield destination / repo.relative_to(root), {
            "path": str(destination), "branch": branch, "source": str(root),
            "base_revision": revision,
        }
    except BaseException:
        # The run is not available yet, so remove only the fresh checkout we created.
        git(root, "worktree", "remove", "--force", str(destination))
        git(root, "branch", "-D", branch)
        raise
