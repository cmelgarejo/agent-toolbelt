import contextlib
import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from feature import check_integration, coordinate, load_feature
from run_worktree import git


class FeatureTest(unittest.TestCase):
    def test_manifest_orders_tasks_and_rejects_cycles(self):
        with tempfile.TemporaryDirectory() as directory:
            manifest = Path(directory) / "feature.json"
            data = {"base": "main", "check": "true",
                    "tasks": {"ui": {"depends_on": ["api"]}, "api": {}}}
            manifest.write_text(json.dumps(data))
            _, _, tasks = load_feature(manifest)
            self.assertEqual([name for name, _ in tasks], ["api", "ui"])
            data["tasks"]["api"]["depends_on"] = ["ui"]
            manifest.write_text(json.dumps(data))
            with self.assertRaisesRegex(ValueError, "dependency cycle"):
                load_feature(manifest)

    def test_merges_independent_and_leaves_dependent_waiting_for_verified_base(self):
        heads = {1: "1" * 40, 2: "2" * 40, 3: "3" * 40}
        commits = {1: "a" * 40, 2: "b" * 40, 3: "c" * 40}
        tasks = [
            ("api", {"pr": 1, "head": heads[1]}),
            ("docs", {"pr": 2, "head": heads[2]}),
            ("ui", {"pr": 3, "head": heads[3], "depends_on": ["api"]}),
        ]
        merge_calls = []

        def github(repo, *args):
            if args[0] == "api":
                self.assertIn(f"{commits[1]}...{heads[3]}", args[1])
                return compare_status
            pr = int(args[2])
            if args[1] == "merge":
                self.assertEqual(args[-2:], ("--match-head-commit", heads[pr]))
                merge_calls.append(pr)
                return ""
            return json.dumps({
                "baseRefName": "main", "headRefOid": heads[pr],
                "isCrossRepository": False, "mergeStateStatus": "CLEAN",
                "state": "MERGED" if pr in merge_calls else "OPEN",
                "mergeCommit": {"oid": commits[pr]} if pr in merge_calls else None,
            })

        compare_status = "diverged"
        with patch("feature.gh", side_effect=github), contextlib.redirect_stdout(io.StringIO()) as output:
            self.assertEqual(coordinate(Path("."), "owner/repo", "main", tasks, "squash"),
                             {"api": commits[1], "docs": commits[2]})
            self.assertIn("reviewed head lacks prerequisite merges", output.getvalue())
            self.assertEqual(merge_calls, [1, 2])
            compare_status = "ahead"
            self.assertEqual(coordinate(Path("."), "owner/repo", "main", tasks, "squash"),
                             {"api": commits[1], "docs": commits[2], "ui": commits[3]})
            self.assertEqual(merge_calls, [1, 2, 3])

    def test_unconfirmed_merge_blocks_dependents_but_allows_independent_prs(self):
        tasks = [
            ("api", {"pr": 1, "head": "1" * 40}),
            ("ui", {"pr": 2, "head": "2" * 40, "depends_on": ["api"]}),
            ("docs", {"pr": 3, "head": "3" * 40}),
        ]
        merge_calls = []

        def github(repo, *args):
            pr = int(args[2])
            if args[1] == "merge":
                merge_calls.append(pr)
                return ""
            merged = pr == 3 and pr in merge_calls
            return json.dumps({
                "baseRefName": "main", "headRefOid": str(pr) * 40,
                "isCrossRepository": False, "mergeStateStatus": "CLEAN",
                "state": "MERGED" if merged else "OPEN",
                "mergeCommit": {"oid": "a" * 40} if merged else None,
            })

        with patch("feature.gh", side_effect=github), contextlib.redirect_stdout(io.StringIO()) as output:
            self.assertEqual(coordinate(Path("."), "owner/repo", "main", tasks, "squash"),
                             {"docs": "a" * 40})
        self.assertEqual(merge_calls, [1, 3])
        self.assertIn("PR #1 merge awaiting confirmation", output.getvalue())
        self.assertIn("ui: waiting for api", output.getvalue())

    def test_rejects_head_change_before_merging_any_pr(self):
        tasks = [("api", {"pr": 1, "head": "1" * 40}),
                 ("ui", {"pr": 2, "head": "2" * 40})]
        views = [json.dumps({"baseRefName": "main", "headRefOid": head,
                             "isCrossRepository": False}) for head in ("1" * 40, "3" * 40)]
        with patch("feature.gh", side_effect=views) as github:
            with self.assertRaisesRegex(ValueError, "head changed"):
                coordinate(Path("."), "owner/repo", "main", tasks, "squash")
        self.assertEqual(github.call_count, 2)

    def test_integration_checks_remote_tree_without_touching_local_changes(self):
        with tempfile.TemporaryDirectory() as directory:
            repo = Path(directory) / "project"
            remote = Path(directory) / "remote"
            repo.mkdir()
            remote.mkdir()
            git(remote, "init", "--bare")
            git(repo, "init", "-b", "main")
            git(repo, "remote", "add", "origin", str(remote))
            answer = repo / "answer"
            answer.write_text("ready\n")
            git(repo, "add", "answer")
            git(repo, "-c", "user.name=Fixture", "-c", "user.email=fixture@example.invalid",
                "-c", "commit.gpgsign=false", "commit", "-m", "Add answer")
            git(repo, "push", "origin", "main")
            revision = git(repo, "rev-parse", "HEAD")
            answer.write_text("local commit\n")
            git(repo, "add", "answer")
            git(repo, "-c", "user.name=Fixture", "-c", "user.email=fixture@example.invalid",
                "-c", "commit.gpgsign=false", "commit", "-m", "Advance local HEAD")
            local_head = git(repo, "rev-parse", "HEAD")
            self.assertNotEqual(local_head, revision)
            answer.write_text("local\n")
            worktrees = git(repo, "worktree", "list", "--porcelain")
            with contextlib.redirect_stdout(io.StringIO()) as output:
                self.assertEqual(check_integration(repo, "main", "test \"$(cat answer)\" = ready",
                                                   {"api": revision}), 0)
            self.assertIn(f"Feature verified at {revision}", output.getvalue())
            self.assertEqual(answer.read_text(), "local\n")
            self.assertEqual(git(repo, "rev-parse", "HEAD"), local_head)
            self.assertEqual(git(repo, "worktree", "list", "--porcelain"), worktrees)
