"""CLI acceptance tests for the first executable software-factory slice."""

import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
import sqlite3

CLI = Path(__file__).with_name("toolbelt.py").resolve()


class FactoryRuntimeTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.repo = self.root / "project"
        self.repo.mkdir()
        (self.repo / "atb.toml").write_text("")
        self.home = self.root / "state"
        self.env = dict(os.environ, TOOLBELT_HOME=str(self.home), PYTHONDONTWRITEBYTECODE="1")

    def cli(self, *args, code=0):
        result = subprocess.run([sys.executable, str(CLI), *map(str, args)], cwd=self.repo,
                                env=self.env, text=True, capture_output=True)
        self.assertEqual(result.returncode, code, result.stdout + result.stderr)
        self.stderr = result.stderr
        return result.stdout.strip()

    def manifest(self, name, value):
        path = self.repo / name
        path.write_text(json.dumps(value))
        return path

    def project(self, require_approval=True):
        brief = self.manifest("brief.json", {
            "title": "Ready file", "problem": "The answer is stale", "users": "Maintainers",
            "constraints": ["Use the current CLI"], "acceptance": ["Answer is ready"]})
        project = self.cli("factory", "create", brief, "--repo", self.repo)
        roadmap = self.manifest("roadmap.json", {
            "goal": "Make the answer ready", "milestones": [{"id": "M1", "goal": "Deliver ready answer"}]})
        args = ["factory", "roadmap", project, roadmap]
        if require_approval:
            args.append("--require-approval")
        self.cli(*args)
        return project

    def sprint(self, project):
        return self.manifest("sprint.json", {
            "name": "Answer", "goal": "Set and verify the answer",
            "stories": [{"id": "ST-1", "title": "Ready answer", "criteria": [
                {"id": "AC-1", "given": "The project is open", "when": "The sprint is checked",
                 "then": "The answer file exists", "check": "test -f answer"},
                {"id": "AC-2", "given": "The answer file exists", "when": "It is checked",
                 "then": "It contains ready", "check": "grep -qx ready answer"},
            ]}]})

    def install_harnesses(self):
        bin_dir = self.root / "bin"
        bin_dir.mkdir()
        script = bin_dir / "harness.py"
        script.write_text("""import json, sys
from pathlib import Path
harness = sys.argv[1]
prompt = sys.stdin.read() if harness == "pi" else sys.argv[3 if harness == "agy" else 5]
result = json.loads(prompt.split("Return a JSON file: ", 1)[1].splitlines()[0])
phase = result["attempt"].rsplit("/", 1)[-1]
mode = Path(sys.argv[0]).with_name("mode").read_text()
if phase == "implement":
    Path("answer").write_text("wrong\\n" if mode == "reject" else "ready\\n")
    result["changed_paths"] = ["answer"]
elif phase in ("review", "verify"):
    result["verdict"] = "pass"
elif phase == "document":
    result["markdown"] = "# Sprint evidence"
result["summary"] = f"{harness} handled {phase}"
answer = json.dumps(result)
if harness == "agy":
    answer = json.dumps({"status": "SUCCESS", "response": answer})
elif harness == "opencode":
    answer = json.dumps({"type": "text", "part": {"text": answer}})
elif harness == "pi":
    answer = json.dumps({"type": "message_end", "message": {"role": "assistant",
                         "content": [{"type": "text", "text": answer}],
                         "usage": {"input": 1, "output": 1, "totalTokens": 2}}})
print(answer)
""")
        self.mode = bin_dir / "mode"
        self.mode.write_text("reject")
        for harness in ("agy", "opencode", "pi"):
            launcher = bin_dir / harness
            launcher.write_text(f"#!/bin/sh\nexec {sys.executable} {script} {harness} \"$@\"\n")
            launcher.chmod(0o755)
        self.env["PATH"] = str(bin_dir) + os.pathsep + self.env["PATH"]

    def test_roadmap_gate_and_criterion_qa_retry_resume_and_staleness(self):
        project = self.project()
        self.sprint(project)
        status = json.loads(self.cli("factory", "status", project))
        self.assertTrue(status["roadmap"]["approval_required"])
        self.assertFalse(status["roadmap"]["approved"])
        self.cli("factory", "start-sprint", project, "--repairs", "0", code=2)
        self.cli("factory", "approve", project, "--version", "2", code=2)
        self.cli("factory", "approve", project, "--version", "1", "--note", "Reviewed roadmap")
        self.cli("factory", "sprint", project, self.repo / "sprint.json")
        self.install_harnesses()
        self.cli("factory", "start-sprint", project, "--repairs", "0",
                 "--plan", "agy", "--design", "agy", "--implement", "opencode",
                 "--review", "pi", "--document", "pi", code=1)
        start_stderr = self.stderr
        run_line = next((line for line in self.stderr.splitlines() if line.startswith("Run ")), None)
        self.assertIsNotNone(run_line, self.stderr)
        run_id = run_line.removeprefix("Run ")
        workflow_events = self.cli("status", run_id, "--events")
        self.assertIn("attempt_started", workflow_events, start_stderr + "\n" + workflow_events)
        self.assertNotIn("approval_requested", workflow_events)
        failed = json.loads(self.cli("factory", "status", project))["sprint"]
        self.assertEqual(failed["run"]["id"], run_id)
        self.assertEqual(failed["run"]["phase"], "implement")
        self.assertEqual({item["id"]: item["status"] for item in failed["criteria"]},
                         {"AC-1": "pass", "AC-2": "fail"}, workflow_events)
        self.mode.write_text("normal")
        self.cli("run", run_id, "--plan", "agy", "--design", "agy", "--implement", "opencode",
                 "--review", "pi", "--document", "pi")
        checks = [json.loads(row) for row in self.cli("status", run_id, "--events").splitlines()]
        criterion_checks = [item for item in checks if item["type"] == "checked"]
        latest_checks = {item["criterion_id"]: item for item in criterion_checks}
        self.assertEqual(set(latest_checks), {"AC-1", "AC-2"})
        self.assertTrue(all(item["passed"] for item in latest_checks.values()))
        passed = json.loads(self.cli("factory", "status", project))["sprint"]
        self.assertEqual({item["id"]: item["status"] for item in passed["criteria"]},
                         {"AC-1": "pass", "AC-2": "pass"})
        self.assertEqual(passed["result"], "incomplete")
        self.assertEqual(passed["independent_spec_review"], "not_implemented_in_this_slice")
        self.assertEqual(passed["write_isolation"], "not_enforced_by_this_slice")
        (self.repo / "answer").write_text("changed after QA\n")
        stale = json.loads(self.cli("factory", "status", project))["sprint"]
        self.assertEqual({item["status"] for item in stale["criteria"]}, {"stale"})

    def test_new_brief_invalidates_roadmap_and_missing_checks_stay_pending(self):
        project = self.project(require_approval=False)
        sprint = self.sprint(project)
        self.cli("factory", "sprint", project, sprint)
        status = json.loads(self.cli("factory", "status", project))["sprint"]
        self.assertEqual({item["status"] for item in status["criteria"]}, {"pending"})
        self.cli("factory", "revise-brief", project, self.manifest("brief2.json", {
            "title": "Revised", "problem": "Different problem", "users": "Maintainers"}))
        self.cli("factory", "start-sprint", project, code=2)
        stale = json.loads(self.cli("factory", "status", project))["sprint"]
        self.assertFalse(stale["current"])
        self.assertEqual(stale["result"], "pending")

    def test_worktree_start_failure_rolls_back_run_and_link(self):
        project = self.project(require_approval=False)
        self.cli("factory", "sprint", project, self.sprint(project))
        self.cli("factory", "start-sprint", project, "--worktree", code=2)
        status = json.loads(self.cli("factory", "status", project))["sprint"]
        self.assertIsNone(status["run"])
        with sqlite3.connect(self.home / "runs.db") as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM runs").fetchone()[0], 0)


if __name__ == "__main__":
    unittest.main()
