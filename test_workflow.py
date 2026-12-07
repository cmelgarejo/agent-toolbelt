import hashlib
import json
import os
from pathlib import Path
import shlex
import shutil
import signal
import subprocess
import sys
import tempfile
import time
import unittest


CLI = Path(__file__).with_name("toolbelt.py").resolve()


class WorkflowTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.repo = self.root / "project"
        self.repo.mkdir()
        (self.repo / "atb.toml").touch()
        self.file = self.root / "handoff.json"
        self.env = dict(os.environ, TOOLBELT_HOME=str(self.root / "state"),
                        PYTHONDONTWRITEBYTECODE="1")

    def cli(self, *args, code=0):
        proc = subprocess.run([sys.executable, CLI, *args], cwd=self.repo,
                              env=self.env,
                              capture_output=True, text=True)
        self.assertEqual(proc.returncode, code, proc.stderr)
        self.stderr = proc.stderr
        return proc.stdout.strip()

    def submit(self, summary, code=0):
        prompt = self.cli("resume", self.run_id)
        result = json.loads(prompt.split("Return a JSON file: ")[-1])
        result["summary"] = summary
        if "verdict" in result:
            result["verdict"] = "pass"
        self.file.write_text(json.dumps(result))
        return self.cli("resume", self.run_id, "--result", self.file, code=code)

    def test_recovery(self):
        def git(*args):
            return subprocess.check_output(["git", *args], cwd=self.repo, text=True).strip()
        git("init", "-q")
        (self.repo / ".toolbelt-check").write_text("grep -qx ready answer || { echo 'expected ready'; exit 7; }")
        git("add", ".")
        git("-c", "user.name=Test", "-c", "user.email=test@example.org", "commit", "-qm", "baseline")
        self.run_id = self.cli("start", "Write answer", "--criterion", "answer contains ready")
        self.submit("Entry point reads answer, currently missing")
        (self.repo / "answer").write_text("wrong\n")
        self.submit("Created answer")
        self.assertEqual(self.submit("Reviewed answer", code=1), "implement")
        status = json.loads(self.cli("status", self.run_id))
        self.assertEqual(status["phase"], "implement")
        self.assertEqual(status["criteria"], ["answer contains ready"])
        fail = status["history"][-1]
        self.assertEqual(fail["exit_code"], 7)
        self.assertEqual(fail["before"]["revision"], git("rev-parse", "HEAD"))
        self.assertEqual(self.cli("status", self.run_id, "--log", str(fail["log"])), "expected ready")
        self.assertIn("expected ready", self.cli("resume", self.run_id))
        failed = json.loads(self.cli("status", self.run_id, "--handoff"))
        self.assertEqual(failed["phase"], "implement")
        self.assertFalse(failed["checks"][0]["passed"])
        self.assertEqual(failed["checks"][0]["log"], fail["log"])
        self.assertNotIn("output_tail", failed["checks"][0])
        self.cli("resume", self.run_id, "--result", self.file, code=2)
        (self.repo / "answer").write_text("ready\n")
        self.submit("Corrected answer")
        repaired = json.loads(self.cli("status", self.run_id, "--handoff"))
        self.assertEqual(repaired["checks"], [])
        self.assertNotIn("verify", [item["phase"] for item in repaired["handoffs"]])
        self.assertNotIn("expected ready", self.cli("resume", self.run_id).split("Verification command:")[0])
        self.assertEqual(self.submit("Reviewed correction"), "completed")
        events = list(map(json.loads, self.cli("status", self.run_id, "--events").splitlines()))
        self.assertEqual(events[-1]["exit_code"], 0)
        self.assertNotEqual(events[-1]["before"], fail["before"])
        self.assertEqual(self.cli("resume", self.run_id), "completed")

    def test_new_and_legacy(self):
        self.run_id = self.cli("start", "Hello", "--criterion", "prints hello", "--new", "--check", "true")
        self.assertIn("small verifiable slice", self.cli("resume", self.run_id))
        self.assertIsNone(json.loads(self.cli("status", self.run_id))["baseline"]["revision"])
        self.assertIn("Task: Hello", self.cli("explore", "Hello"))
        self.file.write_text("Evidence from previous phase")
        for phase in ("implement", "verify"):
            self.assertIn(self.file.read_text(), self.cli(phase, "Hello", "--handoff", self.file))
            self.cli(phase, "Hello", code=2)

    def prepare_automated_run(self):
        bin_dir = self.root / "bin"
        bin_dir.mkdir()
        self.env["PATH"] = str(bin_dir) + os.pathsep + self.env["PATH"]
        script = bin_dir / "harness.py"
        script.write_text("""import json
from pathlib import Path
import sys

name = sys.argv[1]
prompt = sys.stdin.read() if name == "pi" else sys.argv[3 if name == "agy" else 5]
result = json.loads(prompt.split("Return a JSON file: ", 1)[1].splitlines()[0])
phase = result["attempt"].rsplit("/", 1)[-1]
mode = Path(sys.argv[0]).with_name("mode").read_text()
if mode == "skills":
    if phase == "implement":
        result["applied_skills"] = {"caveman": "Condensed handoff"}
        assert prompt.index("UX skill instructions") < prompt.index("Concise skill instructions")
    else:
        assert "UX skill instructions" not in prompt
        assert "Concise skill instructions" not in prompt
if name == "opencode" and mode == "interrupt":
    import time
    Path("answer").write_text("partial")
    Path(sys.argv[0]).with_name("ready").touch()
    time.sleep(60)
if name == "pi" and phase == "implement" and mode == "recover":
    assert Path("answer").read_text() == "partial"
if mode == "linked" and phase == "implement":
    assert "agy handled plan" in prompt
if name == "opencode" and mode == "exit":
    sys.exit(7)
if name == "opencode" and mode == "invalid":
    result["changed_paths"] = "invalid"
elif phase == "implement":
    Path("answer").write_text("wrong\\n" if mode == "reject" else "ready\\n")
    result["changed_paths"] = ["answer"]
elif phase in ("review", "verify"):
    result["verdict"] = "repair" if mode == "review-reject" else "pass"
elif phase == "document":
    result["markdown"] = "# Changed answer"
    result["pr"] = {
        "type": "Hotfix",
        "context": "The baseline answer is stale.",
        "root_cause": "The fixture starts with an outdated answer.",
        "solution": "Replace the outdated fixture value.",
        "changes": "Changed answer.",
        "reproduction": "On the base branch, read answer and observe the old value.",
        "verification": "Run the recorded check on the PR branch and expect ready.",
        "rollout": "Revert the commit to restore the previous answer.",
    }
result["summary"] = f"{name} handled {phase}"
answer = json.dumps(result)
if name == "agy":
    answer = json.dumps({"status": "SUCCESS", "response": answer})
elif name == "opencode":
    print(json.dumps({"type": "step_finish", "part": {"tokens": {"input": 50, "output": 10}}}))
    answer = json.dumps({"type": "text", "part": {"text": answer}})
elif name == "pi":
    answer = json.dumps({"type": "message_end", "message": {"role": "assistant",
                         "content": [{"type": "text", "text": answer}],
                         "usage": {"input": 7, "output": 2, "totalTokens": 9}}})
print(answer)
""")
        for harness in ("agy", "opencode", "pi"):
            launcher = bin_dir / harness
            launcher.write_text(f"#!/bin/sh\nexec {shlex.quote(sys.executable)} "
                                f"{shlex.quote(str(script))} {harness} \"$@\"\n")
            launcher.chmod(0o755)
        self.mode = bin_dir / "mode"
        self.mode.write_text("normal")
        (self.repo / "answer").write_text("before\n")
        self.check = "grep -qx ready answer"
        self.run_id = self.cli("start", "Write answer", "--criterion", "answer contains ready",
                               "--check", self.check)

    def automate(self, implement="opencode", code=0):
        return self.cli("run", self.run_id, "--explore", "agy", "--implement", implement,
                        "--verify", "pi", code=code)

    def events(self):
        return list(map(json.loads, self.cli("status", self.run_id, "--events").splitlines()))

    def test_run_completes_and_is_idempotent(self):
        self.prepare_automated_run()
        self.assertEqual(subprocess.run(self.check, cwd=self.repo, shell=True).returncode, 1)
        self.assertEqual(self.automate().splitlines(), ["implement", "verify", "completed"])
        events = self.events()
        self.assertEqual([e["summary"] for e in events if e["type"] == "handoff"],
                         ["agy handled explore", "opencode handled implement", "pi handled verify"])
        verified = next(e for e in events if e["type"] == "verified")
        self.assertEqual(verified["exit_code"], 0)
        self.assertEqual(verified["before"], verified["after"])
        self.assertEqual(events[-1]["outcome"], "accepted")
        self.assertEqual(self.automate(), "completed")
        self.assertEqual(self.events(), events)

    def test_status_agents_projects_real_execution_events(self):
        self.prepare_automated_run()
        self.automate()
        projection = json.loads(self.cli("status", self.run_id, "--agents"))
        self.assertEqual(projection["schema_version"], 1)
        self.assertEqual([item["role"] for item in projection["executions"]],
                         ["Researcher", "Developer", "QA"])
        for item in projection["executions"]:
            self.assertTrue(item["execution_id"])
            self.assertEqual(item["execution_id"], item["subject_id"])
            self.assertEqual(item["parent_id"], None)
            self.assertEqual(item["status"], "accepted")
            self.assertEqual(item["work_id"], f"{self.run_id}/{item['phase']}")
            self.assertTrue(item["attempt_id"].startswith(f"{self.run_id}/"))
            self.assertIsNotNone(item["started_event_id"])
            self.assertIsNotNone(item["finished_event_id"])
            self.assertIsNotNone(item["started_at"])
            self.assertIsNotNone(item["finished_at"])
            self.assertIn("duration_ms", item["metrics"])
        starts = [e for e in self.events() if e["type"] == "attempt_started"]
        self.assertTrue(all(e["subject_id"] == e["invocation"] for e in starts))

    def test_agent_projection_supports_retries_concurrency_and_legacy(self):
        from agent_events import project_agents

        history = [
            {"id": 1, "type": "attempt_started", "invocation": "a", "attempt": "w",
             "phase": "implement", "role": "builder", "harness": "pi", "parent_id": None},
            {"id": 2, "type": "attempt_started", "invocation": "b", "attempt": "w",
             "phase": "implement", "role": "reviewer", "harness": "codex", "parent_id": "a"},
            {"id": 3, "type": "attempt_finished", "invocation": "a", "outcome": "failed",
             "duration_ms": 12, "tokens": 20, "turns": None},
            {"id": 4, "type": "attempt_started", "invocation": "c", "attempt": "w",
             "phase": "implement", "role": "builder", "harness": "pi"},
            {"id": 5, "type": "attempt_finished", "invocation": "c", "outcome": "accepted",
             "duration_ms": 8, "tokens": None, "turns": 1},
            {"id": 6, "type": "attempt_started", "attempt": "legacy", "phase": "plan"},
        ]
        projected = project_agents(history, "run")
        self.assertEqual(project_agents(history, "run"), projected)
        by_id = {item["execution_id"]: item for item in projected["executions"]}
        self.assertEqual(by_id["a"]["status"], "failed")
        self.assertEqual(by_id["c"]["status"], "accepted")
        self.assertEqual(by_id["b"]["status"], "running")
        self.assertEqual(by_id["b"]["role"], "reviewer")
        self.assertEqual(by_id["b"]["harness"], "codex")
        self.assertEqual(by_id["b"]["parent_id"], "a")
        self.assertIsNone(by_id["legacy:6"]["subject_id"])
        self.assertEqual(by_id["legacy:6"]["status"], "running")
        self.assertEqual(by_id["legacy:6"]["liveness"], "unknown")
        self.assertEqual(by_id["a"]["work_id"], "run/implement")
        self.assertEqual(by_id["a"]["work_id"], by_id["c"]["work_id"])
        self.assertNotEqual(by_id["a"]["execution_id"], by_id["c"]["execution_id"])

    def test_run_resumes_after_failed_handoffs_with_a_different_harness(self):
        self.prepare_automated_run()
        for mode, diagnostic in (("exit", "opencode exited with code 7"),
                                 ("invalid", "Invalid implement handoff field: changed_paths")):
            self.mode.write_text(mode)
            self.automate(code=2)
            self.assertIn(f"implement (opencode): {diagnostic}", self.stderr)
            self.assertEqual([e["phase"] for e in self.events() if e["type"] == "handoff"],
                             ["explore"])
            status = json.loads(self.cli("status", self.run_id))
            self.assertEqual(status["phase"], "implement")
            self.assertEqual(status["last_attempt"]["outcome"], "failed")
            self.assertEqual(status["last_attempt"]["harness"], "opencode")
            self.assertEqual(status["stop_reason"], diagnostic)
        self.assertEqual(self.automate(implement="pi").splitlines(), ["verify", "completed"])
        self.assertEqual([e["summary"] for e in self.events() if e["type"] == "handoff"],
                         ["agy handled explore", "pi handled implement", "pi handled verify"])

    def test_run_stops_at_implementation_after_verification_failure(self):
        self.prepare_automated_run()
        self.mode.write_text("reject")
        self.assertEqual(self.automate(code=1).splitlines(), ["implement", "verify", "implement"])
        self.assertIn("verification failed", self.stderr)
        failed = next(e for e in self.events() if e["type"] == "verified")
        self.assertEqual((failed["exit_code"], failed["next"]), (1, "implement"))
        self.mode.write_text("normal")
        self.assertEqual(self.automate().splitlines(), ["verify", "completed"])
        events = self.events()
        self.assertEqual([e["phase"] for e in events if e["type"] == "handoff"],
                         ["explore", "implement", "verify", "implement", "verify"])
        self.assertEqual([e["next"] for e in events if e["type"] == "verified"],
                         ["implement", "completed"])
        implementation = [item for item in json.loads(
            self.cli("status", self.run_id, "--agents"))["executions"]
                          if item["phase"] == "implement"]
        self.assertEqual(len(implementation), 2)
        self.assertEqual(len({item["work_id"] for item in implementation}), 1)
        self.assertEqual(len({item["execution_id"] for item in implementation}), 2)

    def test_project_profile_and_override_after_interrupt(self):
        self.prepare_automated_run()
        profile = self.repo / ".toolbelt-harnesses.json"
        profile.write_text(json.dumps(dict(explore="agy", implement="opencode", verify="pi")))
        self.mode.write_text("interrupt")
        ready = self.mode.with_name("ready")
        with subprocess.Popen([sys.executable, CLI, "run", self.run_id], cwd=self.repo,
                              env=self.env, start_new_session=True,
                              stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True) as process:
            try:
                deadline = time.monotonic() + 5
                while not ready.exists() and process.poll() is None and time.monotonic() < deadline:
                    time.sleep(0.01)
                self.assertTrue(ready.exists(), "implementation harness did not start")
                running = json.loads(self.cli("status", self.run_id))
                self.assertEqual(running["last_attempt"]["type"], "attempt_started")
                os.killpg(process.pid, signal.SIGINT)
                _, stderr = process.communicate(timeout=5)
                self.assertEqual(process.returncode, 130, stderr)
            finally:
                if process.poll() is None:
                    os.killpg(process.pid, signal.SIGKILL)
        status = json.loads(self.cli("status", self.run_id))
        self.assertEqual(status["phase"], "implement")
        self.assertEqual(status["stop_reason"], "Interrupted by user")
        self.assertEqual(status["last_attempt"]["outcome"], "interrupted")
        self.mode.write_text("recover")
        self.assertEqual(self.cli("run", self.run_id, "--implement", "pi").splitlines(),
                         ["verify", "completed"])
        events = self.events()
        self.assertEqual([e["phase"] for e in events if e["type"] == "handoff"],
                         ["explore", "implement", "verify"])
        started = {e["invocation"] for e in events if e["type"] == "attempt_started"}
        finished = {e["invocation"] for e in events if e["type"] == "attempt_finished"}
        self.assertEqual(started, finished)


    @unittest.skipUnless(sys.version_info >= (3, 11), "atb.toml requires tomllib")
    def test_phase_skills_in_manual_and_automated_prompts(self):
        self.prepare_automated_run()
        ux = self.repo / "UX.md"
        ux.write_text("UX skill instructions")
        concise = self.root / "concise.md"
        concise.write_text("Concise skill instructions")
        (self.repo / "atb.toml").write_text(
            '[skills]\nimpeccable = "UX.md"\n'
            f'caveman = {json.dumps(str(concise))}\n'
            '[phase_skills]\nimplement = ["impeccable", "caveman"]\n'
        )
        self.assertNotIn("UX skill instructions", self.cli("resume", self.run_id))
        self.mode.write_text("skills")
        self.cli("resume", self.run_id, "--harness", "agy")
        prompt = self.cli("resume", self.run_id)
        self.assertLess(prompt.index("UX skill instructions"), prompt.index("Concise skill instructions"))
        self.automate()
        starts = [e for e in self.events() if e["type"] == "attempt_started"]
        self.assertEqual([e["skills"] for e in starts], [
            [],
            [dict(name="impeccable", path=str(ux.resolve()),
                  sha256=hashlib.sha256(ux.read_bytes()).hexdigest()),
             dict(name="caveman", path=str(concise.resolve()),
                  sha256=hashlib.sha256(concise.read_bytes()).hexdigest())],
            [],
        ])

        metrics = json.loads(self.cli("status", self.run_id))["phase_metrics"]
        self.assertEqual(metrics["implement"]["loaded_skills"], {"impeccable": 1, "caveman": 1})
        self.assertEqual(metrics["implement"]["applied_skills"], {"caveman": 1})
        self.assertEqual(metrics["implement"]["skill_application_reports"], 1)
        self.assertIsNone(metrics["implement"]["turns"])
        self.assertEqual(metrics["verify"]["turns"], {"pi_assistant_messages": 1})
        self.assertEqual(metrics["verify"]["turn_reports"], 1)

    def test_skill_claim_and_turn_boundaries(self):
        from workflow import HANDOFF_FIELDS, handoff_details
        from harness_metrics import reported_turns
        result = dict(schema_version=1, **HANDOFF_FIELDS["plan"], applied_skills={"missing": "Used"})
        with self.assertRaisesRegex(ValueError, "outside this assignment"):
            handoff_details(result, "plan", [])
        result["applied_skills"] = {}
        self.assertEqual(handoff_details(result, "plan", [])["applied_skills"], {})
        stream = '\n'.join(json.dumps({"type": kind}) for kind in
                           ("turn.started", "turn.completed", "turn.started", "turn.completed"))
        self.assertEqual(reported_turns("codex", stream), {"codex_completed_turns": 2})
        self.assertIsNone(reported_turns("codex", ""))
        self.assertIsNone(reported_turns("agy", stream))

    @unittest.skipUnless(sys.version_info >= (3, 11), "atb.toml requires tomllib")
    def test_invalid_skill_configuration_leaves_phase_pending(self):
        self.prepare_automated_run()
        config = self.repo / "atb.toml"
        config.write_text('[phase_skills]\nexplore = ["missing"]\n')
        self.automate(code=2)
        self.assertIn("declared skills", self.stderr)
        config.write_text(
            '[skills]\npstack = "missing.md"\n[phase_skills]\nexplore = ["pstack"]\n'
        )
        self.automate(code=2)
        self.assertIn("Cannot read skill 'pstack'", self.stderr)
        self.assertEqual([e["type"] for e in self.events()], ["started"])
        self.assertEqual(json.loads(self.cli("status", self.run_id))["phase"], "explore")


    def test_sdlc_executes_separate_test_review_and_document_phases(self):
        self.prepare_automated_run()
        self.assertEqual(self.cli("sdlc", "Write answer", "--check", self.check,
                                  "--plan", "agy", "--implement", "opencode",
                                  "--review", "pi", "--document", "pi").splitlines(),
                         ["implement", "test", "review", "document", "completed"])
        self.run_id = self.stderr.splitlines()[0].removeprefix("Run ")
        events = self.events()
        self.assertEqual([e["phase"] for e in events if e["type"] == "handoff"],
                         ["plan", "implement", "review", "document"])
        check = next(e for e in events if e["type"] == "checked")
        self.assertEqual((check["check"], check["exit_code"], check["passed"]), ("test", 0, True))
        self.assertEqual(check["before"], check["after"])
        doc = next(e for e in events if e.get("phase") == "document" and e["type"] == "handoff")
        self.assertEqual(json.loads(self.cli("status", self.run_id, "--log", str(doc["log"])))["markdown"],
                         "# Changed answer")

    def test_hil_mac_script_starts_an_isolated_run_and_pauses(self):
        bin_dir = self.root / "bin"
        bin_dir.mkdir()
        codex = bin_dir / "codex"
        codex.write_text(f"#!/bin/sh\nexec {shlex.quote(sys.executable)} -B -c '"
                         """import json, sys
from pathlib import Path

if sys.argv[1:] == ["--version"]:
    print("codex fixture")
else:
    prompt = sys.stdin.read()
    handoff = json.loads(prompt.split("Return a JSON file: ")[-1].splitlines()[0])
    args = sys.argv[1:]
    Path(args[args.index("--output-last-message") + 1]).write_text(json.dumps(handoff))
' "$@"
""")
        codex.chmod(0o755)
        env = dict(self.env, PATH=str(bin_dir) + os.pathsep + self.env["PATH"],
                   ATB_REPO=str(CLI.parent), PYTHON=sys.executable, TMPDIR=str(self.root))
        script = CLI.parent / "scripts" / "test-atb-hil-mac.sh"
        result = subprocess.run(["bash", script], cwd=self.repo, env=env,
                                capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("Waiting for human approval of plan", result.stdout)
        fixture = next(self.root.glob("atb-hil.*"))
        self.assertEqual((fixture / "project" / "answer.txt").read_bytes(), b"before\n")
        worktree = next((fixture / "state" / "worktrees").iterdir())
        self.assertEqual((worktree / "answer.txt").read_bytes(), b"before\n")

    def test_human_review_waits_for_exact_plan_and_design(self):
        self.prepare_automated_run()
        self.cli("workflow", "sdlc-design", "Write answer", "--human-review",
                 "--check", self.check, "--plan", "agy", "--design", "agy",
                 "--implement", "opencode", "--review", "pi", "--document", "pi", code=3)
        self.run_id = self.stderr.splitlines()[0].removeprefix("Run ")
        plan = json.loads(self.cli("status", self.run_id))["pending_approval"]
        self.assertEqual(plan["phase"], "plan")
        self.assertEqual(json.loads(self.cli("status", self.run_id, "--handoff"))["pending_approval"], plan)
        self.assertIn("approve", self.cli("report", self.run_id))
        self.cli("resume", self.run_id, "--harness", "opencode", code=3)
        self.cli("approve", self.run_id, "--log", str(plan["log"] + 50), code=2)
        self.cli("workflow", "build-test", "--from", self.run_id, "--check", self.check, code=2)
        self.assertIn("waiting for human approval", self.stderr)
        self.assertEqual(self.cli("approve", self.run_id, "--log", str(plan["log"])), "design")
        self.cli("resume", self.run_id, code=3)
        design = json.loads(self.cli("status", self.run_id))["pending_approval"]
        self.assertEqual(design["phase"], "design")
        self.assertNotEqual(plan["log"], design["log"])
        self.cli("approve", self.run_id, "--log", str(plan["log"]), code=2)
        self.assertEqual((self.repo / "answer").read_text(), "before\n")
        self.assertEqual([e["phase"] for e in self.events() if e["type"] == "attempt_started"],
                         ["plan", "design"])
        self.assertEqual(self.cli("approve", self.run_id, "--log", str(design["log"])), "implement")
        self.assertEqual(self.cli("resume", self.run_id).splitlines(),
                         ["test", "review", "document", "completed"])
        self.assertEqual((self.repo / "answer").read_text(), "ready\n")
        snapshot = json.loads(self.cli("status", self.run_id, "--handoff"))
        self.assertEqual(snapshot["human_review"], ["plan", "design"])
        self.assertEqual([grant["log"] for grant in snapshot["approvals"]], [plan["log"], design["log"]])
        self.assertIsNone(snapshot["pending_approval"])
        self.assertEqual([e["phase"] for e in self.events() if e["type"] == "approval_granted"],
                         ["plan", "design"])

    def test_optional_human_review_on_standard_sdlc(self):
        self.prepare_automated_run()
        self.cli("sdlc", "Write answer", "--human-review", "--check", self.check,
                 "--plan", "agy", "--implement", "opencode",
                 "--review", "pi", "--document", "pi", code=3)
        self.run_id = self.stderr.splitlines()[0].removeprefix("Run ")
        plan = json.loads(self.cli("status", self.run_id))["pending_approval"]
        self.assertEqual(self.cli("approve", self.run_id, "--log", str(plan["log"])), "implement")
        self.assertEqual(self.cli("resume", self.run_id).splitlines()[-1], "completed")
        self.assertEqual([e["phase"] for e in self.events() if e["type"] == "approval_requested"],
                         ["plan"])

    def test_build_test_reuses_plan_and_resume_keeps_saved_recipe(self):
        self.prepare_automated_run()
        self.assertEqual(self.cli("workflow", "plan", "Write answer", "--plan", "agy"), "completed")
        plan_id = self.stderr.splitlines()[0].removeprefix("Run ")
        config = self.repo / "atb.toml"
        config.write_text('[workflows]\nbuild-test = ["implement", "test"]\n'
                          '[harnesses]\nimplement = "opencode"\n')
        self.mode.write_text("exit")
        self.cli("workflow", "build-test", "--from", plan_id, "--check", self.check, code=2)
        self.run_id = self.stderr.splitlines()[0].removeprefix("Run ")
        config.write_text('[workflows]\nbuild-test = ["document"]\n'
                          '[harnesses]\nimplement = "opencode"\n')
        self.mode.write_text("linked")
        self.assertEqual(self.cli("resume", self.run_id).splitlines(), ["test", "completed"])
        start = self.events()[0]
        self.assertEqual(start["source"], plan_id)
        snapshot = json.loads(self.cli("status", self.run_id, "--handoff"))
        self.assertIsNone(snapshot["attempt"])
        inherited = snapshot["handoffs"][0]
        self.assertEqual(inherited["source_run"], plan_id)
        self.assertIn("agy handled plan", self.cli("status", plan_id, "--log", str(inherited["log"])))
        self.assertEqual(start["recipe"]["phases"], ["implement", "test"])

    def test_review_repairs_are_bounded(self):
        self.prepare_automated_run()
        self.mode.write_text("review-reject")
        self.cli("workflow", "build-review", "Write answer", "--implement", "opencode",
                 "--review", "pi", "--repairs", "1", code=1)
        self.run_id = self.stderr.splitlines()[0].removeprefix("Run ")
        events = self.events()
        self.assertEqual([e["phase"] for e in events if e["type"] == "handoff"],
                         ["implement", "review", "implement", "review"])
        self.assertEqual(events[-1]["outcome"], "verification_rejected")
        self.mode.write_text("normal")
        self.assertEqual(self.cli("resume", self.run_id).splitlines(), ["review", "completed"])

    def test_partial_quality_retry_retires_unrun_checks(self):
        (self.repo / "atb.toml").write_text(
            '[checks]\nlint = "if test -f retry; then touch modified; fi"\n'
            'typecheck = "true"\nbuild = "false"\n')
        self.cli("workflow", "quality", "Run checks", code=1)
        self.run_id = self.stderr.splitlines()[0].removeprefix("Run ")
        (self.repo / "retry").touch()
        self.cli("resume", self.run_id, code=1)
        snapshot = json.loads(self.cli("status", self.run_id, "--handoff"))
        self.assertEqual([(e["check"], e["passed"]) for e in snapshot["checks"]], [("lint", False)])
        self.assertEqual([e["check"] for e in self.events() if e["type"] == "checked"],
                         ["lint", "typecheck", "build", "lint"])

    def test_quality_runs_named_checks_without_an_agent(self):
        (self.repo / "atb.toml").write_text('[checks]\nlint = "true"\ntypecheck = "false"\nbuild = "true"\n')
        self.cli("workflow", "quality", "Check the repository", code=1)
        self.run_id = self.stderr.splitlines()[0].removeprefix("Run ")
        events = self.events()
        self.assertEqual([(e["check"], e["exit_code"]) for e in events if e["type"] == "checked"],
                         [("lint", 0), ("typecheck", 1), ("build", 0)])
        self.assertFalse(any(e["type"] == "attempt_started" for e in events))
        status = json.loads(self.cli("status", self.run_id))
        self.assertEqual(status["phase"], "quality")
        self.assertIn("quality checks failed", status["stop_reason"])


    def test_worktree_survives_interruption_and_records_phase_metrics(self):
        self.prepare_automated_run()

        def git(repo, *args):
            return subprocess.check_output(["git", *args], cwd=repo, text=True).strip()

        git(self.repo, "init", "-q")
        git(self.repo, "add", "answer", "atb.toml")
        git(self.repo, "-c", "user.name=Test", "-c", "user.email=test@example.invalid",
            "commit", "-qm", "Commit baseline")
        (self.repo / "answer").write_text("local edit")
        (self.repo / "notes").write_text("local untracked file")
        original = git(self.repo, "status", "--porcelain")
        original_branch = git(self.repo, "branch", "--show-current")
        self.mode.write_text("interrupt")
        ready = self.mode.with_name("ready")
        command = [sys.executable, CLI, "sdlc", "Write answer", "--worktree",
                   "--check", self.check, "--plan", "agy", "--implement", "opencode",
                   "--review", "pi", "--document", "pi"]
        with subprocess.Popen(command, cwd=self.repo, env=self.env, start_new_session=True,
                              stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True) as process:
            try:
                deadline = time.monotonic() + 10
                while not ready.exists() and process.poll() is None and time.monotonic() < deadline:
                    time.sleep(0.01)
                self.assertTrue(ready.exists(), "implementation harness did not start")
                os.killpg(process.pid, signal.SIGINT)
                _, stderr = process.communicate(timeout=5)
                self.assertEqual(process.returncode, 130, stderr)
            finally:
                if process.poll() is None:
                    os.killpg(process.pid, signal.SIGKILL)

        self.run_id = stderr.splitlines()[0].removeprefix("Run ")
        status = json.loads(self.cli("status", self.run_id))
        worktree = Path(status["worktree"]["path"])
        self.assertEqual(status["phase"], "implement")
        self.assertEqual(status["last_attempt"]["outcome"], "interrupted")
        self.assertIsNone(status["last_attempt"]["tokens"])
        self.assertGreaterEqual(status["last_attempt"]["duration_ms"], 0)
        self.assertEqual(worktree, Path(status["repo"]))
        self.assertEqual((worktree / "answer").read_text(), "partial")
        self.assertEqual(git(worktree, "branch", "--show-current"), f"atb/{self.run_id}")
        self.assertFalse((worktree / "notes").exists())

        report = self.cli("report", self.run_id)
        self.assertIn("**implement**", report)
        self.assertIn(f"atb resume {self.run_id}", report)
        self.assertIn("Interrupted by user", report)
        self.assertIn(str(worktree), report)
        self.assertIn(f"atb/{self.run_id}", report)

        self.mode.write_text("recover")
        self.assertEqual(self.cli("run", self.run_id, "--implement", "pi").splitlines(),
                         ["test", "review", "document", "completed"])
        status = json.loads(self.cli("status", self.run_id))
        self.assertEqual(Path(status["worktree"]["path"]), worktree)
        self.assertEqual((worktree / "answer").read_text(), "ready\n")
        self.assertEqual(git(self.repo, "status", "--porcelain"), original)
        self.assertEqual(git(self.repo, "branch", "--show-current"), original_branch)
        self.assertEqual((self.repo / "answer").read_text(), "local edit")
        events = self.events()
        self.assertEqual([e["phase"] for e in events if e["type"] == "handoff"],
                         ["plan", "implement", "review", "document"])
        metrics = status["phase_metrics"]
        self.assertEqual(metrics["implement"]["executions"], 2)
        self.assertEqual(metrics["implement"]["token_reports"], 1)
        self.assertEqual(metrics["implement"]["tokens"], {"input": 7, "output": 2, "total": 9})
        self.assertIsNone(metrics["test"]["tokens"])
        self.assertIsNone(metrics["plan"]["tokens"])
        self.assertTrue(all(m["duration_ms"] >= 0 for m in metrics.values()))
        report = self.cli("report", self.run_id)
        self.assertIn("**completed**", report)
        self.assertIn("**test**: pass, exit 0", report)
        self.assertIn("input: 7, output: 2, total: 9", report)
        self.assertIn("## Documentation\n\n# Changed answer", report)
        self.assertNotIn(f"atb resume {self.run_id}", report)

    def test_failed_recipe_setup_removes_the_new_worktree_and_branch(self):
        subprocess.run(["git", "init", "-q"], cwd=self.repo, check=True)
        subprocess.run(["git", "add", "atb.toml"], cwd=self.repo, check=True)
        subprocess.run(["git", "-c", "user.name=Test", "-c", "user.email=test@example.invalid",
                        "commit", "-qm", "Commit baseline"], cwd=self.repo, check=True)
        self.cli("sdlc", "Missing test command", "--worktree", code=2)
        self.assertIn("Configure [checks].test", self.stderr)
        worktrees = subprocess.check_output(["git", "worktree", "list", "--porcelain"],
                                           cwd=self.repo, text=True)
        self.assertEqual(worktrees.count("worktree "), 1)
        branches = subprocess.check_output(["git", "branch", "--list", "atb/*"],
                                          cwd=self.repo, text=True)
        self.assertEqual(branches, "")


    def test_report_reads_legacy_runs_without_phase_metrics(self):
        self.run_id = self.cli("start", "Legacy request", "--criterion", "Evidence", "--check", "true")
        self.submit("Legacy exploration")
        report = self.cli("report", self.run_id)
        self.assertIn("Legacy request", report)
        self.assertIn("Legacy exploration", report)
        self.assertNotIn("Phase metrics", report)
        self.cli("report", "missing", code=2)
        self.assertIn("Unknown run missing", self.stderr)

    def test_doctor_checks_harness_startup_and_reports_node_without_starting_a_run(self):
        bin_dir = self.root / "doctor-bin"
        bin_dir.mkdir()
        self.env["PATH"] = str(bin_dir)
        for name, body in {
            "git": "printf 'git version 2.52.0\n'",
            "codex": "test \"$1\" = --version && printf 'codex 1.0\n'",
            "pi": "test \"$1\" = --version && printf 'Pi 1.7.0\n'",
            "node": "printf 'v24.0.0\n'",
        }.items():
            executable = bin_dir / name
            executable.write_text(f"#!/bin/sh\n{body}\n")
            executable.chmod(0o755)
        (self.repo / "atb.toml").write_text('[harnesses]\nreview = "pi"\n')
        self.assertIn("OK codex: codex 1.0", self.cli("doctor"))
        self.assertIn("INFO Node on PATH: v24.0.0", self.cli("doctor", "--harness", "pi"))
        output = self.cli("doctor", "--harness", "pi", "--harness", "agy", code=1)
        self.assertIn("OK pi: Pi 1.7.0", output)
        self.assertIn("FAIL agy: agy was not found on PATH", output)
        self.assertNotIn("codex", output)
        (bin_dir / "pi").write_text("#!/bin/sh\nprintf 'SyntaxError: invalid runtime\n' >&2\nexit 1\n")
        output = self.cli("doctor", "--harness", "pi", code=1)
        self.assertIn("FAIL pi: pi --version exited with code 1: SyntaxError: invalid runtime", output)
        self.assertFalse((self.root / "state").exists())


    def test_preview_and_publish_verified_worktree_once(self):
        self.prepare_automated_run()

        def git(repo, *args):
            return subprocess.check_output(["git", *args], cwd=repo, text=True).strip()

        remote = self.root / "remote"
        remote.mkdir()
        git(remote, "init", "-q", "--bare")
        git(self.repo, "init", "-q", "-b", "main")
        git(self.repo, "config", "user.name", "Toolbelt Test")
        git(self.repo, "config", "user.email", "atb-test@example.invalid")
        (self.repo / "unchanged.txt").write_text("unchanged\n")
        git(self.repo, "add", "answer", "atb.toml", "unchanged.txt")
        git(self.repo, "commit", "-qm", "Baseline")
        base = git(self.repo, "rev-parse", "HEAD")
        git(self.repo, "push", str(remote), "HEAD:refs/heads/main")
        git(self.repo, "remote", "add", "origin", "git@github.com:owner/sandbox.git")

        self.cli("sdlc", "Write answer", "--worktree", "--check", self.check,
                 "--plan", "agy", "--implement", "opencode", "--review", "pi", "--document", "pi")
        self.run_id = self.stderr.splitlines()[0].removeprefix("Run ")
        state = json.loads(self.cli("status", self.run_id))
        worktree = Path(state["worktree"]["path"])
        branch = state["worktree"]["branch"]
        self.assertIn(self.run_id, self.cli("runs"))
        self.assertIn(self.run_id, self.cli("runs", "--repo", worktree))
        other = self.root / "unrelated"
        other.mkdir()
        self.assertNotIn(self.run_id, self.cli("runs", "--repo", other))
        self.assertIn(self.run_id, self.cli("runs", "--all"))

        git(worktree, "rm", "--cached", "unchanged.txt")
        status_before_preview = git(worktree, "status", "--porcelain")
        preview = self.cli("pr", self.run_id)
        self.assertIn("Draft PR preview", preview)
        self.assertIn("+ready", preview)
        self.assertIn("**test**: pass, exit 0", preview)
        self.assertIn("**Change type:** Hotfix", preview)
        self.assertIn("## Root cause analysis", preview)
        self.assertIn("## How to reproduce on the base branch", preview)
        self.assertIn("## How to test this PR", preview)
        self.assertIn("### Changed files\n\n- `answer`", preview)
        self.assertNotIn("unchanged.txt", preview)
        self.assertEqual(git(worktree, "status", "--porcelain"), status_before_preview)
        self.assertEqual(git(worktree, "rev-parse", "HEAD"), base)
        (worktree / "answer").write_text("changed after verification")
        self.cli("pr", self.run_id, "--publish", code=2)
        self.assertIn("Checkout changed since verification", self.stderr)
        self.assertEqual(git(worktree, "rev-parse", "HEAD"), base)
        (worktree / "answer").write_text("ready\n")

        bin_dir = self.root / "bin"
        git_bin = shutil.which("git")
        git_wrapper = bin_dir / "git"
        git_wrapper.write_text(f"""#!{sys.executable}
import os
import sys

args = sys.argv[1:]
if args[:3] == ["push", "--", "origin"]:
    args[2] = {str(remote)!r}
os.execv({git_bin!r}, [{git_bin!r}, *args])
""")
        git_wrapper.chmod(0o755)
        gh = bin_dir / "gh"
        gh.write_text(f"""#!{sys.executable}
import json
from pathlib import Path
import subprocess
import sys

args = sys.argv[1:]
assert args[args.index("--repo") + 1] == "owner/sandbox"
branch = args[args.index("--head") + 1]
state = Path(__file__).with_suffix(".json")
if args[:2] == ["pr", "list"]:
    print(state.read_text() if state.exists() else "[]")
elif args[:2] == ["pr", "create"]:
    assert "--draft" in args
    if not state.with_suffix(".attempted").exists():
        state.with_suffix(".attempted").touch()
        sys.exit("simulated network failure")
    body = Path(args[args.index("--body-file") + 1]).read_text()
    assert "Changed answer" in body
    assert "unchanged.txt" not in body
    assert "exit 0" in body
    assert "The fixture starts with an outdated answer." in body
    assert "Revert the commit to restore the previous answer." in body
    assert "## Phase metrics" not in body
    assert str(Path.cwd()) not in body
    revision = subprocess.check_output(
        [{git_bin!r}, "--git-dir", {str(remote)!r}, "rev-parse", "refs/heads/" + branch],
        text=True,
    ).strip()
    url = "https://github.com/owner/sandbox/pull/1"
    state.write_text(json.dumps([dict(url=url, isCrossRepository=False, headRefName=branch,
                                      headRefOid=revision)]))
    print(url)
else:
    sys.exit(2)
""")
        gh.chmod(0o755)

        self.cli("pr", self.run_id, "--publish", code=2)
        self.assertIn("simulated network failure", self.stderr)
        revision = git(worktree, "rev-parse", "HEAD")
        self.assertEqual(git(worktree, "rev-parse", "HEAD^"), base)
        self.assertEqual(git(remote, "rev-parse", f"refs/heads/{branch}"), revision)
        self.assertEqual(git(remote, "rev-parse", "main"), base)
        for _ in range(2):
            self.assertEqual(self.cli("pr", self.run_id, "--publish"),
                             "https://github.com/owner/sandbox/pull/1")
            self.assertEqual(git(worktree, "rev-parse", "HEAD"), revision)
        self.assertEqual(git(self.repo, "status", "--porcelain"), "")
        publications = [e for e in self.events() if e["type"] == "publication_commit"]
        self.assertEqual(len(publications), 1)
        self.assertEqual(publications[0]["commit"], revision)
        published = [e for e in self.events() if e["type"] == "pr_published"]
        self.assertEqual([e["url"] for e in published], ["https://github.com/owner/sandbox/pull/1"])


class PRDescriptionTest(unittest.TestCase):
    def test_new_document_handoff_requires_complete_pr_sections(self):
        from reporting import PR_FIELDS
        from workflow import handoff_details

        handoff = {"schema_version": 1, "markdown": "Documented change"}
        for pr in ({}, {"type": "Hotfix"}):
            with self.subTest(pr=pr), self.assertRaisesRegex(ValueError, "requires all PR fields"):
                handoff_details({**handoff, "pr": pr}, "document")
        with self.assertRaisesRegex(ValueError, "requires all PR fields"):
            handoff_details(handoff, "document")
        sections = {field: "Fixture section" for field in PR_FIELDS}
        self.assertEqual(handoff_details({**handoff, "pr": sections}, "document")["pr"], sections)

    def test_document_handoff_rejects_invalid_unicode(self):
        from reporting import PR_FIELDS
        from workflow import handoff_details

        sections = {field: "Fixture section" for field in PR_FIELDS}
        sections["context"] = "\ud800"
        handoff = {"schema_version": 1, "markdown": "Documented change", "pr": sections}
        with self.assertRaisesRegex(ValueError, "pr.context must contain valid Unicode"):
            handoff_details(handoff, "document")

    def test_publication_prepares_body_before_pushing(self):
        from argparse import Namespace
        from unittest.mock import Mock, patch
        from publication import run_pr

        branch = "atb/fixture"
        url = "https://github.com/owner/repo.git"
        with tempfile.TemporaryDirectory() as directory:
            home = Path(directory)
            commands = {
                ("check-ref-format", "refs/heads/main"): "",
                ("remote", "get-url", "origin"): url,
                ("remote", "get-url", "--push", "--all", "origin"): url,
                ("rev-parse", "HEAD"): "1" * 40,
            }
            record_commit = Mock()
            with patch("publication.verified_checkout", return_value=(home, branch, "2" * 40, True)), \
                    patch("publication.existing_pr", return_value=None), \
                    patch("publication.git", side_effect=lambda repo, *args: commands[args]), \
                    patch("publication.pr_body", return_value="\ud800"):
                with self.assertRaises(UnicodeEncodeError):
                    run_pr({"id": "fixture", "request": "Change answer"},
                           Namespace(publish=True, base="main"), home, Mock(), record_commit, Mock())
            record_commit.assert_not_called()

    def test_legacy_description_preserves_paths_and_changes_heading(self):
        from reporting import render_pr_body

        run = {
            "history": [{"type": "checked", "check": "test", "passed": True,
                         "exit_code": 0, "command": "python /tmp/app-tools/check.py"}],
            "request": "Update release notes", "criteria": [], "repo": "/tmp/app",
        }
        body = render_pr_body(run, ["notes\n\nrelease.md", " notes.txt ", "docs/tmp/app/test.py"])
        self.assertIn(r"- `notes\n\nrelease.md`", body.splitlines())
        self.assertIn("- `  notes.txt  `", body.splitlines())
        self.assertIn("- `docs/tmp/app/test.py`", body.splitlines())
        self.assertIn("## Changes\n\n### Changed files", body)
        self.assertIn("Update release notes", body)


    def test_legacy_prose_redacts_checkout_paths_and_renders_as_utf8(self):
        from reporting import render_pr_body

        run = {
            "request": "Reproduced in /tmp/app.",
            "repo": "/tmp/app", "criteria": [],
            "worktree": {"path": "/tmp/my repo"},
            "history": [{"type": "handoff", "phase": "document", "details": {
                "markdown": r"Also checked /tmp/app, and /tmp/my\ repo." + " Saved text: \ud800"
            }}],
        }
        body = render_pr_body(run, ["docs/tmp/app/test.py"])
        self.assertIn("Reproduced in [local checkout path omitted].", body)
        self.assertIn(r"[local checkout path omitted]. Saved text: \ud800", body)
        self.assertNotIn(r"/tmp/my\ repo", body)
        self.assertIn("- `docs/tmp/app/test.py`", body)
        body.encode("utf-8")

    def test_published_evidence_keeps_commands_in_the_local_report(self):
        from reporting import render_pr_body

        commands = (
            "cd /tmp/app/subdir && python /tmp/app/check.py",
            r"cd /tmp/my\ repo && pytest",
            "cd /tmp/app; python -m unittest",
            "python3 -m unittest",
        )
        for command in commands:
            with self.subTest(command=command):
                run = {"repo": "/tmp/my repo", "request": "Update tests", "criteria": [], "history": [
                    {"type": "checked", "check": "test", "passed": True, "exit_code": 0, "command": command}
                ]}
                body = render_pr_body(run, [])
                self.assertNotIn(command, body)
                self.assertIn("**test**: pass, exit 0.", body)
                self.assertIn("See the local run report for the exact commands.", body)

    def test_nested_and_unfinished_fences_are_contained_by_their_sections(self):
        from reporting import render_pr_body

        pr = {
            "context": "- ```sh\n  echo ready\n  ```",
            "root_cause": "```sh\necho example\n```\u00a0",
        }
        run = {"request": "Update release notes", "criteria": [], "history": [
            {"type": "handoff", "phase": "document", "details": {"pr": pr}}
        ]}
        body = render_pr_body(run, ["notes.md"])
        self.assertIn("> - ```sh\n>   echo ready\n>   ```\n\n## Root cause analysis", body)
        self.assertIn("> echo example\n> ```\u00a0\n\n## Solution", body)
        self.assertIn("## Verification evidence", body)

    def test_staged_and_committed_file_lists_include_submodule_updates(self):
        from publication import pr_body
        from run_worktree import git

        with tempfile.TemporaryDirectory() as directory:
            repo = Path(directory)
            git(repo, "init", "-q")

            def commit(message):
                git(repo, "-c", "user.name=Fixture", "-c", "user.email=fixture@example.invalid",
                    "-c", "commit.gpgsign=false", "-c", "core.hooksPath=/dev/null",
                    "commit", "--allow-empty", "-qm", message)
                return git(repo, "rev-parse", "HEAD")

            previous = commit("Previous submodule revision")
            current = commit("Current submodule revision")
            git(repo, "update-index", "--add", "--cacheinfo", f"160000,{previous},vendor")
            base = commit("Add submodule")
            git(repo, "config", "diff.ignoreSubmodules", "all")
            git(repo, "update-index", "--cacheinfo", f"160000,{current},vendor")
            run = {"history": [], "request": "Update vendor", "criteria": []}
            self.assertIn("- `vendor`", pr_body(run, repo, ("--cached", base)).splitlines())
            head = commit("Update submodule")
            self.assertIn("- `vendor`", pr_body(run, repo, (base, head)).splitlines())

    def test_unterminated_html_comment_does_not_hide_generated_sections(self):
        from reporting import render_pr_body

        pr = {
            "context": "Context\n\n<!-- unfinished note",
            "root_cause": "```html\n<!-- example inside a fence\n```",
            "solution": "<PRE>example",
        }
        run = {"request": "Update release notes", "criteria": [], "history": [
            {"type": "handoff", "phase": "document", "details": {"pr": pr}}
        ]}
        body = render_pr_body(run, ["notes.md"])
        self.assertIn("> <!-- unfinished note\n> ```\n\n## Root cause analysis", body)
        self.assertIn("> <!-- example inside a fence\n> ```\n> ````\n\n## Solution", body)
        self.assertIn("> <PRE>example\n> ```\n\n## Changes", body)
        self.assertIn("## Verification evidence", body)


@unittest.skipUnless(sys.version_info >= (3, 11), "atb.toml requires tomllib")
class OnlineSkillTest(unittest.TestCase):
    def test_defaults_overrides_and_disabling(self):
        from unittest.mock import patch
        from skill_config import load_phase_skills

        phases = ("explore", "implement", "verify")
        with tempfile.TemporaryDirectory() as directory:
            config = Path(directory) / "atb.toml"
            with patch("skill_config.read_remote", return_value=b"# A skill") as download:
                self.assertEqual(
                    [skill.name for skill in load_phase_skills(directory, "explore", phases)], ["pstack"]
                )
                skills = load_phase_skills(directory, "implement", phases)
                self.assertEqual([skill.name for skill in skills], ["impeccable", "caveman"])
                self.assertTrue(all(skill.source.startswith("https://") for skill in skills))
                config.touch()
                download.reset_mock()
                self.assertEqual(load_phase_skills(directory, "implement", phases), [])
                download.assert_not_called()
                config.write_text('[skills]\nimpeccable = false\n'
                                  'caveman = "https://example.org/skills/SKILL.md"\n'
                                  '[phase_skills]\nimplement = ["impeccable", "caveman"]\n')
                skills = load_phase_skills(directory, "implement", phases)
                self.assertEqual([skill.name for skill in skills], ["caveman"])
                download.assert_called_with("https://example.org/skills/SKILL.md")
                self.assertEqual(skills[0].sha256, hashlib.sha256(b"# A skill").hexdigest())

    def test_plain_http_is_rejected(self):
        from skill_config import read_remote

        with self.assertRaisesRegex(ValueError, "must use HTTPS"):
            read_remote("http://example.org/SKILL.md")


class OpenCodeOutputTest(unittest.TestCase):
    def test_final_text_after_tool_progress(self):
        from unittest.mock import patch
        from workflow import launch_harness

        events = [
            {"type": "step_start"},
            {"type": "text", "part": {"text": "Checking the README"}},
            {"type": "tool_use", "part": {"text": "Tool output"}},
            {"type": "step_finish"},
            {"type": "step_start"},
            {"type": "text", "part": {"text": '{"schema_version":'}},
            {"type": "text", "part": {"text": '1}' }},
        ]
        stdout = "\n".join(map(json.dumps, events))
        completed = subprocess.CompletedProcess([], 0, stdout)
        with patch("workflow.subprocess.run", return_value=completed) as run:
            self.assertEqual(json.loads(launch_harness("opencode", "prompt", ".", "implement")),
                             {"schema_version": 1})
        self.assertEqual(run.call_args.args[0], ["opencode", "run", "--format", "json", "prompt"])

    def test_missing_or_malformed_output(self):
        from workflow import opencode_answer

        for stdout, message in (("", "no final assistant text"),
                                ('{"type":"step_start"}', "no final assistant text"),
                                ("not an event", "invalid JSONL event at line 1")):
            with self.subTest(stdout=stdout), self.assertRaisesRegex(ValueError, message):
                opencode_answer(stdout)


class HarnessUsageTest(unittest.TestCase):
    def test_pi_startup_diagnostic_omits_the_bundled_source(self):
        from unittest.mock import patch
        from workflow import launch_harness

        stderr = (
            "file:///pi/dist/cli.js:47\n" + ("bundled_source;" * 5000) + "\n"
            "SyntaxError: The requested module does not provide an export\n"
            "    at ModuleJob.run (node:internal/modules/esm/module_job:220:21)\n"
            "Node.js v20.20.2\n"
        )
        result = subprocess.CompletedProcess([], 1, "", stderr)
        with patch("workflow.subprocess.run", return_value=result) as run:
            with self.assertRaises(ValueError) as raised:
                launch_harness("pi", "prompt", ".", "review")
        diagnostic = str(raised.exception)
        self.assertIn("pi exited with code 1", diagnostic)
        self.assertIn("SyntaxError:", diagnostic)
        self.assertIn("Node.js v20.20.2", diagnostic)
        self.assertNotIn("bundled_source", diagnostic)
        run.assert_called_once()

    def test_counts_completed_turns_without_guessing_totals(self):
        from harness_metrics import token_counts

        codex = "\n".join(map(json.dumps, [
            {"type": "turn.completed", "usage": {"input_tokens": 100, "output_tokens": 6,
                                                  "cached_input_tokens": 10}},
            {"type": "turn.completed", "usage": {"input_tokens": 30, "output_tokens": 4}},
        ]))
        self.assertEqual(token_counts("codex", codex), {"input": 130, "output": 10, "cache_read": 10})
        self.assertIsNone(token_counts("agy", '{"status":"SUCCESS","response":"some text"}'))
        self.assertIsNone(token_counts("codex", '{"type":"turn.failed"}'))

    def test_counts_opencode_steps_and_ignores_unreported_fields(self):
        from harness_metrics import token_counts

        opencode = "\n".join(map(json.dumps, [
            {"type": "step_finish", "part": {"tokens": {"input": 3, "output": 1,
                                                         "cache": {"read": 2, "write": 0}}}},
            {"type": "step_finish", "part": {"tokens": {"input": 4, "output": 2, "reasoning": 1}}},
        ]))
        self.assertEqual(token_counts("opencode", opencode),
                         {"input": 7, "output": 3, "cache_read": 2, "cache_write": 0, "reasoning": 1})

    def test_pi_uses_the_final_assistant_message_and_counts_provider_usage(self):
        from harness_metrics import pi_answer, token_counts

        pi = "\n".join(map(json.dumps, [
            {"type": "message_end", "message": {"role": "assistant", "stopReason": "toolUse",
                                              "content": [{"type": "text", "text": "Investigating"}],
                                              "usage": {"input": 8, "output": 2}}},
            {"type": "message_end", "message": {"role": "assistant", "stopReason": "stop",
                                              "content": [{"type": "text", "text": '{"done":true}'}],
                                              "usage": {"input": 12, "output": 1}}},
        ]))
        self.assertEqual(json.loads(pi_answer(pi)), {"done": True})
        self.assertEqual(token_counts("pi", pi), {"input": 20, "output": 3})
