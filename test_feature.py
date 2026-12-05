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

    def test_reports_independent_prs_and_waits_for_reviewed_dependency(self):
        heads = {1: "1" * 40, 2: "2" * 40, 3: "3" * 40}
        tasks = [
            ("api", {"pr": 1, "head": heads[1]}),
            ("docs", {"pr": 2, "head": heads[2]}),
            ("ui", {"pr": 3, "head": heads[3], "depends_on": ["api"]}),
        ]
        api_merged = False
        compare_status = "diverged"
        api_merge = "a" * 40

        def github(repo, *args):
            if args[0] == "api":
                self.assertIn(f"{api_merge}...{heads[3]}", args[1])
                return compare_status
            self.assertEqual(args[:2], ("pr", "view"))
            pr = int(args[2])
            merged = pr == 1 and api_merged
            return json.dumps({
                "baseRefName": "main", "headRefOid": heads[pr],
                "isCrossRepository": False, "mergeStateStatus": "CLEAN",
                "state": "MERGED" if merged else "OPEN",
                "mergeCommit": {"oid": api_merge} if merged else None,
            })

        with patch("feature.gh", side_effect=github), patch("feature.target_tip", return_value=api_merge), \
                contextlib.redirect_stdout(io.StringIO()) as output:
            self.assertEqual(coordinate(Path("."), "owner/repo", "main", tasks), {})
            self.assertIn("docs: PR #2 ready to merge in GitHub", output.getvalue())
            self.assertIn("ui: waiting for api", output.getvalue())
            api_merged = True
            self.assertEqual(coordinate(Path("."), "owner/repo", "main", tasks), {"api": api_merge})
            self.assertIn("reviewed head lacks prerequisite merges", output.getvalue())
            compare_status = "ahead"
            coordinate(Path("."), "owner/repo", "main", tasks)
            self.assertIn("ui: PR #3 ready to merge in GitHub", output.getvalue())

    def test_waits_for_consistent_dependency_merge_evidence(self):
        from feature import run_feature

        sha = "1" * 40
        tasks = {"api": {"pr": 1, "head": sha},
                 "ui": {"pr": 2, "head": sha, "depends_on": ["api"]}}
        dependent = {"state": "MERGED", "mergeCommit": {"oid": "2" * 40}}
        with tempfile.TemporaryDirectory() as directory:
            manifest = Path(directory) / "feature.json"
            manifest.write_text(json.dumps({"base": "main", "check": "true", "tasks": tasks}))
            for api in ({"state": "OPEN", "mergeStateStatus": "CLEAN"},
                        {"state": "MERGED", "mergeCommit": {"oid": None}}):
                with self.subTest(api=api), patch("feature.git", return_value="https://github.com/owner/repo"), \
                        patch("feature.view_pr", side_effect=[api, dependent]), \
                        patch("feature.check_integration") as check, \
                        contextlib.redirect_stdout(io.StringIO()) as output:
                    self.assertEqual(run_feature(["integrate", str(manifest)]), 1)
                    check.assert_not_called()
                    self.assertIn("ui: waiting for api", output.getvalue())

    def test_target_must_contain_prerequisite_before_dependents_are_ready(self):
        prerequisite_merge = "a" * 40
        base_tip = "b" * 40
        dependent_head = "c" * 40
        tasks = [
            ("api", {"pr": 1, "head": "1" * 40}),
            ("ui", {"depends_on": ["api"]}),
            ("cli", {"pr": 2, "head": dependent_head, "depends_on": ["api"]}),
        ]
        views = [
            {"state": "MERGED", "mergeCommit": {"oid": prerequisite_merge}},
            {"state": "OPEN", "mergeStateStatus": "CLEAN"},
        ]
        with patch("feature.view_pr", side_effect=views), patch("feature.target_tip", return_value=base_tip), \
                patch("feature.gh", return_value="diverged") as github, \
                contextlib.redirect_stdout(io.StringIO()) as output:
            self.assertEqual(coordinate(Path("."), "owner/repo", "main", tasks), {})
        github.assert_called_once_with(Path("."), "api",
                                       f"repos/owner/repo/compare/{prerequisite_merge}...{base_tip}",
                                       "--jq", ".status")
        self.assertIn(f"main at {base_tip} lacks merge {prerequisite_merge}", output.getvalue())
        self.assertIn("ui: waiting for api", output.getvalue())
        self.assertIn("cli: waiting for api", output.getvalue())

    def test_fetch_uses_the_advertised_sha_and_reports_target_movement(self):
        revision = "a" * 40
        with patch("feature.target_tip", side_effect=[revision, "b" * 40]), \
                patch("feature.git", side_effect=ValueError("commit unavailable")) as git_call:
            with self.assertRaisesRegex(ValueError, "Target changed before the integration check"):
                check_integration(Path("."), "main", "true", {})
        git_call.assert_called_once_with(Path("."), "fetch", "--no-tags", "--no-write-fetch-head",
                                         "origin", revision)

    def test_rejects_head_change_before_merging_any_pr(self):
        tasks = [("api", {"pr": 1, "head": "1" * 40}),
                 ("ui", {"pr": 2, "head": "2" * 40})]
        views = [json.dumps({"baseRefName": "main", "headRefOid": head,
                             "isCrossRepository": False}) for head in ("1" * 40, "3" * 40)]
        with patch("feature.gh", side_effect=views) as github:
            with self.assertRaisesRegex(ValueError, "head changed"):
                coordinate(Path("."), "owner/repo", "main", tasks)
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
