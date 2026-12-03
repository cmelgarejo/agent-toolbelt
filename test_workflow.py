import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest


CLI = Path(__file__).with_name("toolbelt.py").resolve()


class WorkflowTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.repo = self.root / "project"
        self.repo.mkdir()
        self.file = self.root / "handoff.json"

    def cli(self, *args, code=0):
        proc = subprocess.run([sys.executable, CLI, *args], cwd=self.repo,
                              env=dict(os.environ, TOOLBELT_HOME=str(self.root / "state")),
                              capture_output=True, text=True)
        self.assertEqual(proc.returncode, code, proc.stderr)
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
