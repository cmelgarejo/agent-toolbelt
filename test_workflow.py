import hashlib
import json
import os
from pathlib import Path
import shlex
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
        self.cli("resume", self.run_id, "--result", self.file, code=2)
        (self.repo / "answer").write_text("ready\n")
        self.submit("Corrected answer")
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
result["summary"] = f"{name} handled {phase}"
answer = json.dumps(result)
if name == "agy":
    answer = json.dumps({"status": "SUCCESS", "response": answer})
elif name == "opencode":
    answer = json.dumps({"type": "text", "part": {"text": answer}})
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
