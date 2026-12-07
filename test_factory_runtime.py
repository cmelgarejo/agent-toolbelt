"""CLI acceptance tests for the first executable software-factory slice."""

import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import shutil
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

    def cli(self, *args, code=0, cwd=None):
        result = subprocess.run([sys.executable, str(CLI), *map(str, args)], cwd=cwd or self.repo,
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
        handoff = json.loads(self.cli("status", run_id, "--handoff"))
        self.assertEqual({item["criterion_id"] for item in handoff["checks"]}, {"AC-1", "AC-2"})
        self.assertTrue(all(item["log"] for item in handoff["checks"]))
        self.cli("factory", "start-sprint", project, "--repairs", "0", code=2)
        self.assertIn("already has run", self.stderr)
        (self.repo / "answer").write_text("changed after failed QA\n")
        changed_failed = json.loads(self.cli("factory", "status", project))["sprint"]
        self.assertEqual({item["status"] for item in changed_failed["criteria"]}, {"stale"})
        self.mode.write_text("normal")
        self.assertEqual(self.cli("resume", run_id, "--harness", "opencode"), "test")
        after_repair = json.loads(self.cli("factory", "status", project))["sprint"]
        self.assertEqual({item["status"] for item in after_repair["criteria"]}, {"stale"})
        self.cli("resume", run_id)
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
        self.cli("factory", "start-sprint", project, "--repairs", "0", code=2)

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

    def test_concurrent_roadmaps_get_distinct_serial_versions(self):
        project = self.project()
        files = [self.manifest(name, {"goal": name, "milestones": [name]})
                 for name in ("roadmap-a.json", "roadmap-b.json")]
        barrier = self.root / "barrier-counter"
        hook = self.root / "python-hooks"
        hook.mkdir()
        (hook / "sitecustomize.py").write_text(f'''import os, time
from pathlib import Path
_read_text = Path.read_text
def _barrier_read_text(self, *args, **kwargs):
    if self.name in {{"roadmap-a.json", "roadmap-b.json"}}:
        counter = Path(os.environ["ATB_TEST_FACTORY_BARRIER"])
        marker = counter.with_name(counter.name + "-" + str(os.getpid()))
        marker.touch(exist_ok=True)
        deadline = time.monotonic() + 2
        while time.monotonic() < deadline:
            if len(list(counter.parent.glob(counter.name + "-*"))) >= 2:
                break
            time.sleep(0.01)
    return _read_text(self, *args, **kwargs)
Path.read_text = _barrier_read_text
''')
        concurrent_env = dict(self.env, PYTHONPATH=str(hook), ATB_TEST_FACTORY_BARRIER=str(barrier))
        command = [sys.executable, str(CLI), "factory", "roadmap", project]
        processes = [subprocess.Popen(command + [str(path), "--require-approval"], cwd=self.repo,
                                      env=concurrent_env, text=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
                     for path in files]
        results = [process.communicate(timeout=15) + (process.returncode,) for process in processes]
        self.assertTrue(all(code == 0 for _, _, code in results), results)
        history = json.loads(self.cli("factory", "status", project))["history"]
        versions = [entry["version"] for entry in history if entry["type"] == "roadmap"]
        self.assertEqual(versions, [1, 2, 3])
        self.cli("factory", "approve", project, "--version", "2", code=2)
        self.cli("factory", "approve", project, "--version", "3")

    def test_old_roadmap_cannot_be_approved_after_brief_revision(self):
        project = self.project()
        self.cli("factory", "revise-brief", project, self.manifest("new-brief.json", {
            "title": "New title", "problem": "Changed", "users": "Maintainers"}))
        self.cli("factory", "approve", project, "--version", "1", code=2)
        self.assertIn("older brief", self.stderr)

    def test_factory_override_cannot_skip_pd_sdlc_or_qa(self):
        project = self.project(require_approval=False)
        self.cli("factory", "sprint", project, self.sprint(project))
        (self.repo / "atb.toml").write_text('[workflows]\nsdlc-design = ["implement"]\n')
        self.cli("factory", "start-sprint", project, code=2)
        self.assertIn("must use exactly plan, design, implement, test, review, and document phases in that order",
                      self.stderr)
        with sqlite3.connect(self.home / "runs.db") as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM runs").fetchone()[0], 0)
        (self.repo / "atb.toml").write_text(
            '[workflows]\nsdlc-design = ["plan", "design", "implement", "test", "verify", "review", "document"]\n')
        self.cli("factory", "start-sprint", project, code=2)
        self.assertIn("must use exactly", self.stderr)
        with sqlite3.connect(self.home / "runs.db") as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM runs").fetchone()[0], 0)

    def test_bad_sprint_can_be_abandoned_then_replaced_without_resuming_old_run(self):
        project = self.project(require_approval=False)
        sprint = self.sprint(project)
        bad_spec = json.loads(sprint.read_text())
        bad_spec["stories"][0]["criteria"][0]["check"] = "exit 1"
        sprint.write_text(json.dumps(bad_spec))
        self.cli("factory", "sprint", project, sprint)
        self.install_harnesses()
        self.mode.write_text("normal")
        self.cli("factory", "start-sprint", project, "--repairs", "0",
                 "--plan", "agy", "--design", "agy", "--implement", "opencode",
                 "--review", "pi", "--document", "pi", code=1)
        run_line = next(line for line in self.stderr.splitlines() if line.startswith("Run "))
        run_id = run_line.removeprefix("Run ")
        self.assertEqual(json.loads(self.cli("status", run_id))["phase"], "implement")
        with sqlite3.connect(self.home / "runs.db") as db:
            db.execute("INSERT INTO events(task,kind,data) VALUES(?,?,?)", (
                run_id, "attempt_started", json.dumps({"invocation": "active-probe", "attempt": "probe",
                                                        "phase": "implement", "harness": "opencode"})))
        self.cli("factory", "abandon-run", project, run_id, "--note", "Invalid criterion", code=2)
        self.assertIn("active harness invocation", self.stderr)
        with sqlite3.connect(self.home / "runs.db") as db:
            db.execute("INSERT INTO events(task,kind,data) VALUES(?,?,?)", (
                run_id, "attempt_finished", json.dumps({"invocation": "active-probe", "attempt": "probe",
                                                         "phase": "implement", "harness": "opencode",
                                                         "outcome": "interrupted"})))
        abandoned_message = self.cli("factory", "abandon-run", project, run_id,
                                     "--note", "Invalid criterion")
        self.assertIn("abandoned", abandoned_message)
        abandoned = json.loads(self.cli("factory", "status", project))["sprint"]
        self.assertEqual(abandoned["result"], "abandoned")
        self.assertEqual(abandoned["run"]["phase"], "abandoned")
        handoff = json.loads(self.cli("status", run_id, "--handoff"))
        self.assertIsNone(handoff["attempt"])
        report = self.cli("report", run_id)
        self.assertIn("Status: **Abandoned**", report)
        self.assertNotIn("Resume:", report)
        events = [json.loads(line) for line in self.cli("status", run_id, "--events").splitlines()]
        self.assertTrue(any(item["type"] == "abandoned" for item in events))
        self.cli("resume", run_id, code=2)
        self.assertIn("was abandoned", self.stderr)
        self.cli("factory", "start-sprint", project, code=2)
        self.assertIn("was abandoned", self.stderr)
        corrected = self.sprint(project)
        self.cli("factory", "sprint", project, corrected)
        status = json.loads(self.cli("factory", "status", project))["sprint"]
        self.assertEqual(status["version"], 2)
        self.assertEqual(status["result"], "pending")

    def test_active_human_review_run_blocks_brief_revision_until_it_finishes(self):
        project = self.project(require_approval=False)
        self.cli("factory", "sprint", project, self.sprint(project))
        self.install_harnesses()
        self.mode.write_text("normal")
        self.cli("factory", "start-sprint", project, "--human-review", "--repairs", "0",
                 "--plan", "agy", "--design", "agy", "--implement", "opencode",
                 "--review", "pi", "--document", "pi", code=3)
        run_line = next(line for line in self.stderr.splitlines() if line.startswith("Run "))
        run_id = run_line.removeprefix("Run ")
        self.cli("factory", "start-sprint", project, "--human-review", "--repairs", "0", code=2)
        self.assertIn("already has run", self.stderr)
        self.cli("factory", "revise-brief", project, self.manifest("early-brief.json", {
            "title": "Too soon", "problem": "Race", "users": "Maintainers"}), code=2)
        self.assertIn("active sprint run", self.stderr)
        status = json.loads(self.cli("status", run_id))
        self.cli("approve", run_id, "--log", status["pending_approval"]["log"])
        self.cli("resume", run_id, code=3)
        status = json.loads(self.cli("status", run_id))
        self.assertEqual(status["pending_approval"]["phase"], "design")
        self.cli("approve", run_id, "--log", status["pending_approval"]["log"])
        self.cli("resume", run_id)
        final = json.loads(self.cli("factory", "status", project))
        self.assertEqual(final["sprint"]["run"]["phase"], "completed")
        self.assertEqual(final["brief_version"], 1)
        self.cli("factory", "revise-brief", project, self.manifest("after-brief.json", {
            "title": "After sprint", "problem": "Changed after completion", "users": "Maintainers"}))
        final = json.loads(self.cli("factory", "status", project))
        self.assertFalse(final["sprint"]["current"])
        self.assertEqual(final["sprint"]["result"], "pending")

    def test_abandoned_hil_run_has_no_pending_gate_but_cannot_supply_unapproved_plan(self):
        project = self.project(require_approval=False)
        self.cli("factory", "sprint", project, self.sprint(project))
        self.install_harnesses()
        self.cli("factory", "start-sprint", project, "--human-review", "--repairs", "0",
                 "--plan", "agy", "--design", "agy", "--implement", "opencode",
                 "--review", "pi", "--document", "pi", code=3)
        run_line = next(line for line in self.stderr.splitlines() if line.startswith("Run "))
        run_id = run_line.removeprefix("Run ")
        before = json.loads(self.cli("status", run_id))
        self.assertEqual(before["pending_approval"]["phase"], "plan")
        self.cli("factory", "abandon-run", project, run_id, "--note", "Discard pending plan")
        status = json.loads(self.cli("status", run_id))
        handoff = json.loads(self.cli("status", run_id, "--handoff"))
        self.assertEqual(status["phase"], "abandoned")
        self.assertIsNone(status["pending_approval"])
        self.assertIsNone(handoff["pending_approval"])
        report = self.cli("report", run_id)
        self.assertIn("Abandoned", report)
        self.assertNotIn("Waiting for human approval", report)
        self.assertNotIn("Approve:", report)
        self.cli("workflow", "sdlc-design", "Reuse plan", "--repo", self.repo,
                 "--from", run_id, "--plan", "agy", code=2)
        self.assertIn("has a plan waiting for human approval", self.stderr)

    def test_missing_workspace_keeps_factory_history_and_marks_evidence_stale(self):
        project = self.project(require_approval=False)
        self.cli("factory", "sprint", project, self.sprint(project))
        self.install_harnesses()
        self.mode.write_text("normal")
        self.cli("factory", "start-sprint", project, "--repairs", "0", "--plan", "agy",
                 "--design", "agy", "--implement", "opencode", "--review", "pi", "--document", "pi")
        shutil.move(self.repo, self.root / "renamed-project")
        status = json.loads(self.cli("factory", "status", project, cwd=self.root))
        self.assertEqual(status["brief"]["title"], "Ready file")
        self.assertEqual(status["roadmap"]["proposal"]["goal"], "Make the answer ready")
        self.assertFalse(status["sprint"]["run"]["workspace_available"])
        self.assertEqual({case["status"] for case in status["sprint"]["criteria"]}, {"stale"})


if __name__ == "__main__":
    unittest.main()
