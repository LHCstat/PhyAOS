import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
from unittest import TestCase

from phyaos.research_plan import MAX_PLAN_BYTES
from phyaos.research_planning import prepare_planning_request
from phyaos.research_workflow import canonical


class ResearchPlanningCLITests(TestCase):
    def test_prepared_request_at_byte_limit_can_be_read_by_adopt(self):
        with TemporaryDirectory() as temporary:
            directory = Path(temporary)
            goal = directory / "goal.txt"
            parameters = {"allowed_actions": ["assert-equal"], "max_seconds": 30, "parallelism": 1}
            sample = prepare_planning_request("x", "identity", **parameters)
            goal.write_text("x" * (MAX_PLAN_BYTES - len(canonical(sample)) + 1), encoding="utf-8")
            cmd = [sys.executable, "-m", "phyaos", "research-plan"]
            output = subprocess.check_output([*cmd, "prepare", str(goal), "--project", "identity", "--action",
                                              "assert-equal", "--max-seconds", "30", "--parallelism", "1"], timeout=25)
            saved = directory / "request.json"
            saved.write_bytes(output)
            self.assertEqual(len(output.rstrip(b"\r\n")), MAX_PLAN_BYTES)
            pin = json.loads(output)["request_sha256"]
            proposal = directory / "proposal.json"
            proposal.write_text(json.dumps({"schema_version": 1, "request_sha256": pin, "steps": []}),
                                encoding="utf-8")
            rejected = subprocess.run([*cmd, "adopt", str(saved), str(proposal), "--sha256", pin],
                                      capture_output=True, encoding="utf-8", timeout=25)
            self.assertEqual(rejected.returncode, 2)
            self.assertIn("steps must be a JSON array", rejected.stderr)

    def test_prepares_adopts_and_executes_a_pinned_plan(self):
        with TemporaryDirectory() as temporary:
            directory = Path(temporary)
            state = directory / "state"
            goal = directory / "goal.md"
            goal.write_text("Check a proposed numerical identity for the local study.\n", encoding="utf-8")
            args = [sys.executable, "-m", "phyaos", "--state-dir", str(state)]

            def cli(*operation, expected=0):
                result = subprocess.run([*args, *map(str, operation)], capture_output=True, encoding="utf-8", timeout=25)
                self.assertEqual(result.returncode, expected, result.stderr)
                return json.loads(result.stdout) if expected == 0 else result.stderr

            prepare = ("research-plan", "prepare", goal, "--project", "identity", "--action", "assert-equal",
                       "--parallelism", "1", "--max-seconds")
            error = cli(*prepare, "0.99999999999999999", expected=2)
            self.assertIn("cannot preserve", error)
            request = cli(*prepare, "30")
            pin = request["request_sha256"]
            request_path = directory / "request.json"
            request_path.write_text(json.dumps(request), encoding="utf-8")
            proposal = directory / "proposal.json"
            proposal.write_text("[" * 40 + "0" + "]" * 40, encoding="utf-8")
            error = cli("research-plan", "adopt", request_path, proposal, "--sha256", pin, expected=2)
            self.assertIn("32-level nesting limit", error)
            value = 4
            for _ in range(28):
                value = [value]
            proposal.write_text(json.dumps({"schema_version": 1, "request_sha256": pin, "steps": [
                {"id": "check", "action": "assert-equal", "inputs": {"actual": value, "expected": value}},
            ]}), encoding="utf-8")
            adoption = cli("research-plan", "adopt", request_path, proposal, "--sha256", pin)
            self.assertFalse(state.exists())
            saved = directory / "adoption.json"
            saved.write_text(json.dumps(adoption), encoding="utf-8")
            error = cli("research", saved, "--plan-sha256", "0" * 64, expected=2)
            self.assertIn("expected execution plan pin", error)
            self.assertFalse(state.exists())
            completed = cli("research", saved, "--plan-sha256", adoption["plan_sha256"])
            self.assertEqual(completed["status"], "succeeded")
            self.assertEqual(completed["project"], "identity")
            self.assertEqual(completed["plan_sha256"], adoption["plan_sha256"])
            self.assertEqual(completed["steps"]["check"]["status"], "succeeded")
