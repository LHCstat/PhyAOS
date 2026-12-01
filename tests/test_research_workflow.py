from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from phyaos.research_workflow import ResearchWorkflow
from phyaos.runtime import write_json


def step(name, *, after=(), inputs=None, approve=False, attempts=1, when=None):
    row = {"id": name, "action": "assert-equal", "after": list(after), "attempts": attempts,
           "inputs": {"actual": 1, "expected": 1} if inputs is None else inputs,
           "approval": approve, "timeout": 10}
    if when is not None:
        row["when"] = when
    return row


def plan(*steps):
    return {"schema_version": 1, "project": "sample", "description": "Inspect frozen results",
            "steps": list(steps), "max_seconds": 30, "parallelism": 2}


class ResearchWorkflowTests(unittest.TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.workflow = ResearchWorkflow(Path(directory.name))

    def test_waits_for_approval_and_does_not_execute_completed_nodes_twice(self):
        task = plan(step("baseline"), step("release", after=("baseline",), approve=True,
                         inputs={"actual": {"$step": "baseline", "field": "passed"}, "expected": True}))
        paused = self.workflow.run(task)
        self.assertEqual(paused["status"], "waiting_approval")
        self.assertEqual(paused["steps"]["baseline"]["status"], "succeeded")
        resumed = self.workflow.run(task, approve=("release", "Lab reviewer"))
        self.assertEqual(resumed["status"], "succeeded")
        self.assertEqual(resumed["steps"]["release"]["approved_by"], "Lab reviewer")
        self.assertEqual(self.workflow.run(task), resumed)
        self.assertEqual(len(resumed["steps"]["baseline"]["attempts"]), 1)
        self.assertEqual(len(resumed["steps"]["release"]["attempts"]), 1)

    def test_retries_and_preserves_failed_attempts_and_conditions(self):
        task = plan(step("baseline", attempts=2), step("ignore", after=("baseline",),
                    when={"step": "baseline", "field": "passed", "equals": False}))
        with patch("phyaos.research_workflow.run_action", side_effect=[ValueError("test failure"), {"passed": True}]):
            result = self.workflow.run(task)
        self.assertEqual(result["status"], "succeeded")
        self.assertEqual([item["status"] for item in result["steps"]["baseline"]["attempts"]], ["failed", "succeeded"])
        self.assertEqual(result["steps"]["ignore"]["status"], "skipped")

    def test_uncertain_attempt_is_not_reissued_automatically(self):
        task = plan(step("baseline", approve=True, attempts=2))
        paused = self.workflow.run(task)
        path = self.workflow.root / paused["run_id"] / "state.json"
        paused["steps"]["baseline"]["status"] = "running"
        paused["steps"]["baseline"]["attempts"].append({"status": "running"})
        write_json(path, paused)
        with patch("phyaos.research_workflow.run_action") as execute:
            result = self.workflow.run(task)
        execute.assert_not_called()
        self.assertEqual(result["status"], "interrupted")
        self.assertEqual(result["steps"]["baseline"]["status"], "interrupted")

    def test_unknown_action_is_rejected_before_any_node_executes(self):
        task = plan(step("baseline"), {**step("another"), "action": "shell"})
        with self.assertRaisesRegex(ValueError, "action"):
            self.workflow.run(task)

    def test_resume_rejects_altered_archived_plan_or_attempt_evidence(self):
        task = plan(step("baseline"), step("release", after=("baseline",), approve=True))
        result = self.workflow.run(task)
        directory = Path(result["directory"])
        attempt = result["steps"]["baseline"]["attempts"][0]
        archived = directory / "plan.json"
        changed = {**task, "project": "impostor"}
        write_json(archived, changed)
        with self.assertRaisesRegex(ValueError, "Frozen plan"):
            self.workflow.run(task, approve=("release", "Lab reviewer"))
        write_json(archived, task)
        write_json(directory / attempt["directory"] / "inputs.json", changed)
        with self.assertRaisesRegex(ValueError, "evidence"):
            self.workflow.run(task, approve=("release", "Lab reviewer"))

    def test_step_names_cannot_alias_attempt_directories(self):
        task = plan(step("long-dependency-step-identifier-1"), step("d92fb6c5aa6b"))
        result = self.workflow.run(task)
        self.assertEqual(result["status"], "succeeded")
        paths = {row["attempts"][0]["directory"] for row in result["steps"].values()}
        self.assertEqual(len(paths), 2)

    def test_attempt_budget_includes_input_persistence(self):
        task = {**plan(step("baseline")), "max_seconds": 1}
        stamp = [0]

        def slow_write(path, data):
            write_json(path, data)
            if path.name == "inputs.json":
                stamp[0] += 2

        with patch("phyaos.research_workflow.time", side_effect=lambda: stamp[0]), \
                patch("phyaos.research_workflow.write_json", side_effect=slow_write):
            result = self.workflow.run(task)
        self.assertEqual(result["steps"]["baseline"]["attempts"][0]["status"], "timed_out")

    def test_expired_approval_is_not_recorded(self):
        task = plan(step("baseline"), step("release", after=("baseline",), approve=True))
        with patch("phyaos.research_workflow.time", return_value=0):
            result = self.workflow.run(task)
        self.assertEqual(result["status"], "waiting_approval")
        with patch("phyaos.research_workflow.time", return_value=31):
            result = self.workflow.run(task, approve=("release", "Lab reviewer"))
        self.assertEqual(result["status"], "failed")
        self.assertNotIn("approved_by", result["steps"]["release"])
