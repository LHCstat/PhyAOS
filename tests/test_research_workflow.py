from json import loads
from pathlib import Path
from subprocess import TimeoutExpired
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from phyaos.research_workflow import ResearchWorkflow
from phyaos.memory_service import MemoryService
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
        self.state_dir = Path(directory.name)
        self.workflow = ResearchWorkflow(self.state_dir)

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

    def test_resume_rechecks_nested_scientific_archive_before_approval(self):
        from phyaos.science_reproduction import REQUIRED_ARTIFACTS, seal_archive

        reproduction = {**step("study"), "action": "reproduce", "inputs": {"study": "fhs-2005"}}
        task = plan(reproduction, step("release", after=("study",), approve=True))

        def synthetic_reproduction(action, inputs, attempt_dir, run_dir, deadline, cancel, state_dir):
            archive = attempt_dir / "archive"
            archive.mkdir(parents=True)
            for name in {*REQUIRED_ARTIFACTS, "prediction.json"}:
                (archive / name).write_text("{}", encoding="utf-8")
            run_id = "a" * 32
            return {"directory": str(archive), "run_id": run_id, "evidence_sha256": seal_archive(archive, run_id)}

        with patch("phyaos.research_workflow.run_action", side_effect=synthetic_reproduction):
            paused = self.workflow.run(task)
        prediction = Path(paused["steps"]["study"]["output"]["directory"]) / "prediction.json"
        manifest_path = prediction.with_name("manifest.json")
        manifest = loads(manifest_path.read_text(encoding="utf-8"))
        write_json(manifest_path, {**manifest, "run_id": "b" * 32})
        with self.assertRaisesRegex(ValueError, "manifest.*changed"):
            self.workflow.run(task, approve=("release", "Lab reviewer"))
        write_json(manifest_path, manifest)
        prediction.write_text('{"fabricated":true}', encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "Digest mismatch for prediction.json"):
            self.workflow.run(task, approve=("release", "Lab reviewer"))

    def test_recalls_project_memory_and_captures_workflow_result_once(self):
        service = MemoryService(self.state_dir)
        service.store.remember("sample", "process", "frozen", "Existing frozen lab procedure", "plan-a")
        service.store.remember("other", "process", "frozen", "Different private procedure", "plan-b")
        task = plan(step("baseline"))
        result = self.workflow.run(task)
        context = (Path(result["directory"]) / "memory-context.json").read_text(encoding="utf-8")
        self.assertIn("Existing frozen lab procedure", context)
        self.assertNotIn("Different private procedure", context)
        self.assertEqual(self.workflow.run(task), result)
        self.assertEqual(len(service.store.search("sample", kind="task")), 1)

    def test_routes_by_capability_without_launching_agents(self):
        route = {**step("choose"), "action": "backend-route", "inputs": {
            "allowed": ["claude", "codex"], "required": ["read_only"], "permission": "read-only",
        }}
        with patch("phyaos.research_workflow.execute") as execute:
            result = self.workflow.run(plan(route))
        execute.assert_not_called()
        self.assertEqual(result["steps"]["choose"]["output"]["candidates"], ["claude", "codex"])

    def test_rejects_cross_project_memory_before_starting_a_worker(self):
        recall = {**step("recall"), "action": "memory-recall", "inputs": {"project": "other", "query": None}}
        with patch("phyaos.research_workflow.run_action") as worker:
            result = self.workflow.run(plan(recall))
        worker.assert_not_called()
        self.assertIn("own project", result["steps"]["recall"]["error"])

    def test_tool_uses_an_in_process_cancellable_call_and_seals_its_input(self):
        call = {**step("tool"), "action": "tool-call", "inputs": {"name": "fixture-tool", "version": 2, "input": {}}}
        with (patch("phyaos.research_workflow.execute") as execute,
              patch("phyaos.tool_factory.ToolFactory.call", return_value={"status": "completed"}) as tool):
            result = self.workflow.run(plan(call))
        execute.assert_not_called()
        self.assertEqual(tool.call_args.kwargs["version"], 2)
        self.assertFalse(tool.call_args.kwargs["cancel"].is_set())
        self.assertGreater(tool.call_args.kwargs["timeout"], 0)
        self.assertIn("action-input.json", result["steps"]["tool"]["attempts"][0]["artifacts"])

    def test_attempt_marks_wrapped_tool_execution_timeout(self):
        from phyaos.experiment_runner import ExperimentError

        def time_out(*args, **kwargs):
            raise ExperimentError("Tool timed out") from TimeoutExpired("tool", 1)

        with patch("phyaos.research_workflow.run_action", side_effect=time_out):
            result = self.workflow.run(plan(step("plain")))
        self.assertEqual(result["steps"]["plain"]["attempts"][0]["status"], "timed_out")

    def test_materials_check_reuses_packaged_wannier_validator(self):
        check = {**step("mat"), "action": "materials-check", "inputs": {
            "checker": "wannier90-hr", "input": "Synthetic 1x1 Hamiltonian\n1\n1\n1\n0 0 0 1 1 1.0 0.0\n",
        }}
        result = self.workflow.run(plan(check))
        self.assertEqual(result["steps"]["mat"]["output"]["status"], "pass")

    def test_autoresearch_scores_frozen_cases_after_approval(self):
        action = {**step("score", approve=True), "action": "autoresearch-score", "inputs": {
            "source": "print('candidate')", "scorer": "print('scorer')", "cases": {"inputs": [1], "targets": [2]},
            "split": "holdout", "image_id": "sha256:" + "a" * 64,
        }}
        with (
            patch("phyaos.research_workflow.DockerRunner.resolve") as docker,
            patch("phyaos.autoresearch.run_program", side_effect=[([2], 0.1), ({"score": 0}, 0.1)]) as program,
        ):
            docker.return_value.image_id = action["inputs"]["image_id"]
            waiting = self.workflow.run(plan(action))
            self.assertEqual(waiting["status"], "waiting_approval")
            program.assert_not_called()
            result = self.workflow.run(plan(action), approve=("score", "Reviewer"))
        self.assertEqual(result["steps"]["score"]["output"]["score"], 0)
        self.assertEqual(program.call_args_list[0].args[2], [1])
        self.assertEqual(program.call_args_list[1].args[2]["cases"], {"inputs": [1], "targets": [2]})
        with self.assertRaisesRegex(ValueError, "approval"):
            self.workflow.run(plan({**action, "approval": False}))
