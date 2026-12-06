import contextlib
import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from feature import check_integration, coordinate, load_feature, run_feature, target_tip
from publication import GitHubCommandError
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

        with patch("feature.gh", side_effect=github):
            merged, statuses = coordinate(Path("."), "owner/repo", "main", tasks, api_merge)
            self.assertEqual(merged, {})
            self.assertIn("docs: PR #2 ready to merge in GitHub", statuses)
            self.assertIn("ui: waiting for api", statuses)
            api_merged = True
            merged, statuses = coordinate(Path("."), "owner/repo", "main", tasks, api_merge)
            self.assertEqual(merged, {"api": api_merge})
            self.assertIn("ui: blocked (reviewed head lacks prerequisite merges: api)", statuses)
            compare_status = "ahead"
            _, statuses = coordinate(Path("."), "owner/repo", "main", tasks, api_merge)
            self.assertIn("ui: PR #3 ready to merge in GitHub", statuses)

    def test_waits_for_consistent_dependency_merge_evidence(self):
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
                        patch("feature.target_tip", return_value=sha), \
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
        tasks.append(("docs", {}))
        # Compare returns "diverged" for a shared base and can return 404
        # when the target is replaced with unrelated history.
        not_found = GitHubCommandError("Not Found", "HTTP/2.0 404 Not Found\n\n{}")
        for comparison in ("HTTP/2.0 200 OK\n\ndiverged", not_found):
            with self.subTest(comparison=comparison), \
                    patch("feature.view_pr", side_effect=views), \
                    patch("feature.gh", side_effect=[comparison]) as github:
                merged, statuses = coordinate(Path("."), "owner/repo", "main", tasks, base_tip)
            self.assertEqual(merged, {})
            github.assert_called_once_with(Path("."), "api",
                                           f"repos/owner/repo/compare/{prerequisite_merge}...{base_tip}",
                                           "--include", "--jq", ".status")
            self.assertIn(f"api: merge {prerequisite_merge} is unverified at main {base_tip}", statuses)
            self.assertIn("ui: waiting for api", statuses)
            self.assertIn("cli: waiting for api", statuses)
            self.assertIn("docs: ready for development or PR registration", statuses)

        forbidden = GitHubCommandError("Forbidden", "HTTP/2.0 403 Forbidden\n\n{}")
        with patch("feature.view_pr", side_effect=views), patch("feature.gh", side_effect=forbidden):
            with self.assertRaises(GitHubCommandError):
                coordinate(Path("."), "owner/repo", "main", tasks, base_tip)

    def test_fetch_uses_the_advertised_sha_and_reports_target_movement(self):
        revision = "a" * 40
        with patch("feature.target_tip", return_value="b" * 40), \
                patch("feature.git", side_effect=ValueError("commit unavailable")) as git_call:
            with self.assertRaisesRegex(ValueError, "Target changed before the integration check"):
                check_integration(Path("."), "main", "true", revision)
        git_call.assert_called_once_with(Path("."), "fetch", "--no-tags", "--no-write-fetch-head",
                                         "origin", revision)

    def test_stale_head_blocks_dependents_but_reports_independent_readiness(self):
        tasks = {
            "api": {"pr": 1, "head": "1" * 40},
            "ui": {"depends_on": ["api"]},
            "docs": {"pr": 2, "head": "2" * 40},
            "cli": {},
        }
        views = [
            json.dumps({"baseRefName": "main", "headRefOid": head, "isCrossRepository": False,
                        "state": "OPEN", "mergeStateStatus": "CLEAN"})
            for head in ("3" * 40, "2" * 40)
        ]
        with tempfile.TemporaryDirectory() as directory:
            manifest = Path(directory) / "feature.json"
            manifest.write_text(json.dumps({"base": "main", "check": "true", "tasks": tasks}))
            for action, expected_code in (("status", 0), ("integrate", 1)):
                with self.subTest(action=action), \
                        patch("feature.git", return_value="https://github.com/owner/repo"), \
                        patch("feature.target_tip", return_value="a" * 40), \
                        patch("feature.gh", side_effect=views) as github, \
                        patch("feature.check_integration") as check, \
                        contextlib.redirect_stdout(io.StringIO()) as output:
                    self.assertEqual(run_feature([action, str(manifest)]), expected_code)
                    self.assertIn("api: blocked (PR #1 head changed", output.getvalue())
                    self.assertIn("ui: waiting for api", output.getvalue())
                    self.assertIn("docs: PR #2 ready to merge in GitHub", output.getvalue())
                    self.assertIn("cli: ready for development or PR registration", output.getvalue())
                    self.assertEqual(github.call_count, 2)
                    check.assert_not_called()

    def test_out_of_order_merge_reports_independent_tasks_and_keeps_integration_pending(self):
        sha = "a" * 40
        tasks = {
            "api": {"pr": 1, "head": "1" * 40},
            "ui": {"pr": 2, "head": "2" * 40, "depends_on": ["api"]},
            "docs": {},
        }
        views = [
            {"state": "MERGED", "mergeCommit": {"oid": sha}},
            {"state": "MERGED", "mergeCommit": {"oid": "b" * 40}},
        ]
        with tempfile.TemporaryDirectory() as directory:
            manifest = Path(directory) / "feature.json"
            manifest.write_text(json.dumps({"base": "main", "check": "true", "tasks": tasks}))
            with patch("feature.git", return_value="https://github.com/owner/repo"), \
                    patch("feature.target_tip", return_value=sha), \
                    patch("feature.view_pr", side_effect=views), \
                    patch("feature.gh", return_value="diverged"), \
                    patch("feature.check_integration") as check, \
                    contextlib.redirect_stdout(io.StringIO()) as output:
                self.assertEqual(run_feature(["integrate", str(manifest)]), 1)
            self.assertIn("ui: blocked (reviewed head lacks prerequisite merges: api)", output.getvalue())
            self.assertIn("docs: ready for development or PR registration", output.getvalue())
            check.assert_not_called()

    def test_status_withholds_readiness_when_target_moves_during_observation(self):
        sha = "a" * 40
        tasks = {
            "api": {"pr": 1, "head": "1" * 40},
            "cli": {"pr": 2, "head": "2" * 40, "depends_on": ["api"]},
        }
        views = [
            {"state": "MERGED", "mergeCommit": {"oid": sha}},
            {"state": "OPEN", "mergeStateStatus": "CLEAN"},
        ]
        with tempfile.TemporaryDirectory() as directory:
            manifest = Path(directory) / "feature.json"
            manifest.write_text(json.dumps({"base": "main", "check": "true", "tasks": tasks}))
            with patch("feature.git", return_value="https://github.com/owner/repo"), \
                    patch("feature.target_tip", side_effect=[sha, "b" * 40]), \
                    patch("feature.view_pr", side_effect=views), \
                    patch("feature.gh", return_value="ahead"), \
                    contextlib.redirect_stdout(io.StringIO()) as output:
                self.assertEqual(run_feature(["status", str(manifest)]), 1)
            self.assertIn("main changed while checking feature PRs", output.getvalue())
            self.assertNotIn("ready to merge", output.getvalue())

    def test_manifest_rejects_duplicate_task_ids(self):
        with tempfile.TemporaryDirectory() as directory:
            manifest = Path(directory) / "feature.json"
            first = json.dumps({"pr": 1, "head": "1" * 40})
            second = json.dumps({"pr": 2, "head": "2" * 40})
            manifest.write_text(
                '{"base":"main","check":"true","tasks":{"api":' + first + ',"api":' + second + '}}'
            )
            with self.assertRaisesRegex(ValueError, "Duplicate feature manifest key 'api'"):
                load_feature(manifest)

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
            merge = git(repo, "rev-parse", "HEAD")
            git(repo, "-c", "user.name=Fixture", "-c", "user.email=fixture@example.invalid",
                "-c", "commit.gpgsign=false", "commit", "--allow-empty", "-m", "Advance remote target")
            git(repo, "push", "origin", "main")
            shallow = Path(directory) / "shallow"
            git(repo, "clone", "--quiet", "--branch", "main", "--depth=1", remote.as_uri(), str(shallow))
            git(repo, "-c", "user.name=Fixture", "-c", "user.email=fixture@example.invalid",
                "-c", "commit.gpgsign=false", "commit", "--allow-empty", "-m", "Advance beyond shallow clone")
            git(repo, "push", "origin", "main", f"{merge}:refs/heads/archive/refs/heads/main")
            revision = git(repo, "rev-parse", "HEAD")
            advertised = git(repo, "ls-remote", "origin", "refs/heads/main")
            self.assertEqual(len(advertised.splitlines()), 2)
            self.assertEqual(target_tip(repo, "main"), revision)
            unicode_branch = "release\u2028notes"
            git(repo, "push", "origin", f"{merge}:refs/heads/{unicode_branch}")
            self.assertEqual(target_tip(repo, unicode_branch), merge)
            check = f'test "$(git rev-parse HEAD)" = {revision} && test "$(cat answer)" = ready'
            answer.write_text("local commit\n")
            git(repo, "add", "answer")
            git(repo, "-c", "user.name=Fixture", "-c", "user.email=fixture@example.invalid",
                "-c", "commit.gpgsign=false", "commit", "-m", "Advance local HEAD")
            local_head = git(repo, "rev-parse", "HEAD")
            self.assertNotEqual(local_head, revision)
            answer.write_text("local\n")
            worktrees = git(repo, "worktree", "list", "--porcelain")
            with contextlib.redirect_stdout(io.StringIO()) as output:
                self.assertEqual(check_integration(repo, "main", check, revision), 0)
            self.assertIn(f"Feature verified at {revision}", output.getvalue())
            self.assertEqual(answer.read_text(), "local\n")
            self.assertEqual(git(repo, "rev-parse", "HEAD"), local_head)
            self.assertEqual(git(repo, "worktree", "list", "--porcelain"), worktrees)

            for absent in (merge, revision):
                with self.assertRaises(ValueError):
                    git(shallow, "cat-file", "-e", absent)
            manifest = Path(directory) / "feature.json"
            manifest.write_text(json.dumps({
                "base": "main", "check": check,
                "tasks": {"api": {"pr": 1, "head": "1" * 40}},
            }))
            view = {"state": "MERGED", "mergeCommit": {"oid": merge}}
            with patch("feature.github_repo", return_value="owner/repo"), \
                    patch("feature.view_pr", return_value=view), patch("feature.gh", return_value="ahead") as api, \
                    contextlib.redirect_stdout(io.StringIO()) as output:
                self.assertEqual(run_feature(["integrate", str(manifest), "--repo", str(shallow)]), 0)
            api.assert_called_once_with(shallow, "api", f"repos/owner/repo/compare/{merge}...{revision}",
                                        "--include", "--jq", ".status")
            self.assertIn(f"Feature verified at {revision}", output.getvalue())
            self.assertEqual(git(shallow, "rev-parse", "--is-shallow-repository"), "true")
