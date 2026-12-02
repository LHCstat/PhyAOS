import argparse
from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event
import unittest
from unittest.mock import patch

from phyaos.research_cli import add_research_command, run_research_command
from phyaos.research_workflow import ResearchWorkflow
from phyaos.runtime import write_json


def agent_step(name, *, approval=True, attempts=2, backend=None):
    return {
        "id": name, "action": "agent-run", "approval": approval, "attempts": attempts,
        "after": [], "timeout": 10, "inputs": {
            "prompt": "Inspect the public fixture", "backend": backend, "required": ["read_only"],
        },
    }


def plan(*steps):
    return {"schema_version": 1, "project": "sample", "description": "Inspect the public fixture",
            "steps": list(steps), "max_seconds": 30, "parallelism": 2}


class ResearchAgentWorkflowTests(unittest.TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name).resolve()
        self.workflow = ResearchWorkflow(self.root)
        self.permit = {"repo": str(self.root), "base_commit": "a" * 40, "backends": ["claude", "codex"],
                       "max_invocations": 1, "include_memory": False, "allow_conditional": False}

    def test_requires_both_operator_permit_and_step_approval(self):
        with self.assertRaisesRegex(ValueError, "operator permit"):
            self.workflow.run(plan(agent_step("review")))
        with self.assertRaisesRegex(ValueError, "approval"):
            self.workflow.run(plan(agent_step("review", approval=False)), agent_permit=self.permit)
        with self.assertRaisesRegex(ValueError, "backend"):
            self.workflow.run(plan(agent_step("review")), agent_permit={**self.permit, "backends": ["other"]})
        with self.assertRaisesRegex(ValueError, "invocations"):
            self.workflow.run(plan(agent_step("review")), agent_permit={**self.permit, "max_invocations": True})

    def test_frozen_permit_reservation_and_default_no_memory_sharing(self):
        task = plan(agent_step("review"))
        paused = self.workflow.run(task, agent_permit=self.permit)
        self.assertEqual(paused["status"], "waiting_approval")
        self.assertEqual(paused["agent_reservations"], 0)
        directory = Path(paused["directory"])
        request = json.loads((directory / "agent-approvals/step-review.json").read_text(encoding="utf-8"))
        self.assertEqual(request["backend"], "claude")
        self.assertEqual(request["inputs"], task["steps"][0]["inputs"])
        with self.assertRaisesRegex(ValueError, "frozen"):
            self.workflow.run(task, agent_permit={**self.permit, "backends": ["codex", "claude"]},
                              approve=("review", "operator"))

        def agent(*args, **kwargs):
            state = json.loads((directory / "state.json").read_text(encoding="utf-8"))
            self.assertEqual(state["agent_reservations"], 1)
            self.assertEqual(state["steps"]["review"]["attempts"][0]["agent_reservation"], 1)
            self.assertEqual(state["steps"]["review"]["approved_by"], "operator")
            self.assertEqual(kwargs["backend"], "claude")
            self.assertEqual(kwargs["permission"], "read-only")
            self.assertFalse(kwargs["include_memory"])
            self.assertIsNone(kwargs["memory_snapshot"])
            self.assertIsNotNone(kwargs["cancel"])
            return {"status": "succeeded", "backend": "claude", "response": "fixture"}

        with patch("phyaos.research_workflow.run_research_agent", side_effect=agent) as run:
            done = self.workflow.run(task, agent_permit=self.permit, approve=("review", "operator"))
            self.assertEqual(self.workflow.run(task, agent_permit=self.permit), done)
        run.assert_called_once()
        self.assertEqual(done["status"], "succeeded")
        self.assertIn("agent-result.json", done["steps"]["review"]["attempts"][0]["artifacts"])

    def test_parallel_steps_respect_shared_cap(self):
        task = plan(agent_step("first"), agent_step("second"))
        self.workflow.run(task, agent_permit=self.permit)
        with patch("phyaos.research_workflow.run_research_agent", return_value={"status": "succeeded"}) as run:
            self.workflow.run(task, agent_permit=self.permit, approve=("first", "operator"))
            done = self.workflow.run(task, agent_permit=self.permit, approve=("second", "operator"))
        run.assert_called_once()
        self.assertEqual(done["agent_reservations"], 1)
        self.assertIn("budget", done["steps"]["second"]["error"])

    def test_definite_backend_failure_uses_the_approved_fallback_order(self):
        task = plan(agent_step("review"))
        permit = {**self.permit, "max_invocations": 2}
        paused = self.workflow.run(task, agent_permit=permit)
        request_path = Path(paused["directory"]) / "agent-approvals/step-review.json"
        request = json.loads(request_path.read_text(encoding="utf-8"))
        self.assertEqual(request["backend_order"], ["claude", "codex"])
        with patch("phyaos.research_workflow.run_research_agent", side_effect=[
            {"status": "unavailable"}, {"status": "succeeded", "backend": "codex"},
        ]) as run:
            result = self.workflow.run(task, agent_permit=permit, approve=("review", "operator"))
        self.assertEqual([call.kwargs["backend"] for call in run.call_args_list], ["claude", "codex"])
        self.assertEqual(result["status"], "succeeded")
        self.assertEqual(result["agent_reservations"], 2)

    def test_python_entry_validates_ids_and_escapes_dos_reserved_stems(self):
        with self.assertRaisesRegex(ValueError, "id"):
            self.workflow.run(plan(agent_step("../../outside")), agent_permit=self.permit)
        self.assertFalse(self.workflow.root.exists())
        paused = self.workflow.run(plan(agent_step("con")), agent_permit=self.permit)
        self.assertTrue((Path(paused["directory"]) / "agent-approvals/step-con.json").is_file())

    def test_operators_with_different_temp_roots_share_one_invocation_cap(self):
        task = plan(agent_step("first"), agent_step("second"))
        self.workflow.run(task, agent_permit=self.permit)
        entered, release = Event(), Event()
        temp_a, temp_b = self.root / "temp-a", self.root / "temp-b"
        temp_a.mkdir()
        temp_b.mkdir()

        def agent(*args, **kwargs):
            entered.set()
            release.wait(10)
            return {"status": "succeeded"}

        with (ThreadPoolExecutor(max_workers=1) as worker,
              patch("phyaos.skill_evolution.gettempdir", side_effect=[str(temp_a), str(temp_b)]),
              patch("phyaos.research_workflow.run_research_agent", side_effect=agent) as run):
            first = worker.submit(self.workflow.run, task, agent_permit=self.permit, approve=("first", "one"))
            try:
                self.assertTrue(entered.wait(10))
                with self.assertRaisesRegex(OSError, "locked by another process"):
                    self.workflow.run(task, agent_permit=self.permit, approve=("second", "two"))
            finally:
                release.set()
            self.assertEqual(first.result()["agent_reservations"], 1)
        run.assert_called_once()

    def test_uncertain_outcome_cannot_retry_automatically_and_keeps_reservation(self):
        permit = {**self.permit, "max_invocations": 2, "include_memory": True}
        task = plan(agent_step("review"))
        self.workflow.run(task, agent_permit=permit)
        with patch("phyaos.research_workflow.run_research_agent", side_effect=OSError("unknown")) as run:
            interrupted = self.workflow.run(task, agent_permit=permit, approve=("review", "operator"))
            replay = self.workflow.run(task, agent_permit=permit)
        run.assert_called_once()
        self.assertTrue(run.call_args.kwargs["include_memory"])
        self.assertIsInstance(run.call_args.kwargs["memory_snapshot"], str)
        self.assertEqual(replay, interrupted)
        self.assertEqual(replay["status"], "interrupted")
        self.assertEqual(replay["agent_reservations"], 1)
        with patch("phyaos.research_workflow.run_research_agent", return_value={"status": "succeeded"}) as run:
            result = self.workflow.run(task, agent_permit=permit, retry_interrupted="review")
        run.assert_called_once()
        self.assertEqual(result["agent_reservations"], 2)
        self.assertEqual(result["status"], "succeeded")

    def test_persisted_running_attempt_requires_explicit_retry(self):
        task = plan(agent_step("review"))
        paused = self.workflow.run(task, agent_permit=self.permit)
        record = paused["steps"]["review"]
        record.update(status="running", approved_by="operator")
        record["attempts"].append({"status": "running", "agent_reservation": 1, "backend": "claude"})
        paused["agent_reservations"] = 1
        write_json(Path(paused["directory"]) / "state.json", paused)
        with patch("phyaos.research_workflow.run_research_agent") as run:
            resumed = self.workflow.run(task, agent_permit=self.permit)
        run.assert_not_called()
        self.assertEqual(resumed["status"], "interrupted")
        self.assertEqual(resumed["agent_reservations"], 1)

    def test_resume_rejects_corrupted_reservation_count(self):
        task = plan(agent_step("review"))
        self.workflow.run(task, agent_permit=self.permit)
        with patch("phyaos.research_workflow.run_research_agent", return_value={"status": "succeeded"}):
            completed = self.workflow.run(task, agent_permit=self.permit, approve=("review", "operator"))
        completed["agent_reservations"] = 0
        write_json(Path(completed["directory"]) / "state.json", completed)
        with self.assertRaisesRegex(ValueError, "reservation ledger"):
            self.workflow.run(task, agent_permit=self.permit)

    def test_tampered_approval_request_prevents_dispatch(self):
        task = plan(agent_step("review"))
        paused = self.workflow.run(task, agent_permit=self.permit)
        request_path = Path(paused["directory"]) / "agent-approvals/step-review.json"
        write_json(request_path, {"backend": "other"})
        with patch("phyaos.research_workflow.run_research_agent") as run:
            with self.assertRaisesRegex(ValueError, "approval request.*changed"):
                self.workflow.run(task, agent_permit=self.permit, approve=("review", "operator"))
        run.assert_not_called()

    def test_cli_parses_permit_and_rejects_partial_options(self):
        parser = argparse.ArgumentParser()
        commands = parser.add_subparsers()
        add_research_command(commands)
        path = self.root / "goal.md"
        path.write_text("Reproduce FHS 2005.", encoding="utf-8")
        partial = parser.parse_args(["research", str(path), "--agent-backend", "codex"])
        partial.state_dir = self.root
        with self.assertRaisesRegex(ValueError, "permit"):
            run_research_command(partial)
        arguments = parser.parse_args(["research", str(path), "--agent-repo", str(self.root),
                                       "--agent-commit", "a" * 40, "--agent-backend", "claude",
                                       "--agent-backend", "codex", "--max-agent-invocations", "1"])
        arguments.state_dir = self.root
        with patch("phyaos.research_cli.ResearchWorkflow") as workflow:
            run_research_command(arguments)
        self.assertEqual(workflow.return_value.run.call_args.kwargs["agent_permit"], self.permit)


if __name__ == "__main__":
    unittest.main()
