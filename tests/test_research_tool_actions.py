from importlib.util import find_spec
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event
from time import time
import unittest
from unittest.mock import patch

from phyaos.research_plan import parse_plan
from phyaos.research_workflow import ResearchWorkflow, run_action


IMAGE = "sha256:" + "b" * 64


@unittest.skipUnless(find_spec("jsonschema"), "install the tools extra")
class ResearchToolActionTests(unittest.TestCase):
    def setUp(self):
        from phyaos.tool_factory import ToolFactory

        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.state_dir = Path(directory.name)
        self.factory = ToolFactory(self.state_dir)
        self.workflow = ResearchWorkflow(self.state_dir)

    def publish(self, number):
        source = f"print({number})\n".encode("ascii")
        draft = self.factory.stage({
            "schema_version": 1, "name": "cell-distance", "description": "Compute lattice distance.",
            "input_schema": {"type": "number"}, "output_schema": {"type": "number"},
            "permissions": ["json-stdio"],
        }, source)
        evaluation = self.factory.registry.add_evaluation(draft["draft_id"], {
            "status": "qualified", "image_id": IMAGE, "source_sha256": draft["source_sha256"],
            "contract_sha256": draft["contract_sha256"], "cases_sha256": "c" * 64,
            "checks": [{"id": "train", "split": "train", "passed": True},
                       {"id": "holdout", "split": "holdout", "passed": True}],
        })
        self.factory.publish(draft["draft_id"], evaluation["evaluation_id"], "test reviewer", "json-stdio")
        return source

    def plan(self, *, versions=(1,), approved=True, value=2):
        inputs = {"task": "lattice distance", "input": value, "allowed": [["cell-distance", v] for v in versions]}
        invoke = {"id": "invoke", "action": "tool-invoke", "after": ["search"], "approval": approved,
                  "when": {"step": "search", "field": "status", "equals": "matched"},
                  "inputs": {**inputs, "selected": {"$step": "search", "field": "selected"}}}
        return {"description": "Synthetic tool workflow", "schema_version": 1, "project": "fixture", "steps": [
            {"id": "search", "action": "tool-discover", "inputs": inputs}, invoke,
        ]}

    def test_hands_selected_version_to_approved_in_process_execution(self):
        source = self.publish(4)
        self.publish(5)
        task = self.plan()

        def run_program(code, filename, value, logs, remaining, cancel, runner, *, unique_keys):
            self.assertEqual((code, filename, value), (source, "tool.py", 2))
            self.assertGreater(remaining(), 0)
            self.assertFalse(cancel.is_set())
            self.assertTrue(unique_keys)
            logs.mkdir()
            (logs / "stdout.log").write_text("4", encoding="utf-8")
            return 4, 0.01

        with (patch("phyaos.research_workflow.execute") as subprocess,
              patch("phyaos.tool_factory.DockerRunner.resolve") as docker,
              patch("phyaos.tool_factory.run_program", side_effect=run_program) as program):
            docker.return_value.image_id = IMAGE
            waiting = self.workflow.run(task)
            self.assertEqual(waiting["status"], "waiting_approval")
            self.assertEqual(waiting["steps"]["search"]["output"]["selected"]["version"], 1)
            self.assertEqual(waiting["steps"]["invoke"]["attempts"], [])
            docker.assert_not_called()
            completed = self.workflow.run(task, approve=("invoke", "reviewer"))
            self.assertEqual(self.workflow.run(task), completed)
        self.assertEqual(completed["status"], "succeeded")
        self.assertEqual(completed["steps"]["invoke"]["output"]["output"], 4)
        self.assertIn("tool/stdout.log", completed["steps"]["invoke"]["attempts"][0]["artifacts"])
        program.assert_called_once()
        subprocess.assert_not_called()

    def test_requires_explicit_approval_on_invoke_step(self):
        with patch("phyaos.research_workflow.run_action") as action:
            with self.assertRaisesRegex(ValueError, "approval"):
                self.workflow.run(self.plan(approved=False))
        action.assert_not_called()

    def test_unrepresentable_fenced_input_cannot_inherit_approved_plan_identity(self):
        self.publish(4)
        plan = self.plan(value=0.0)
        description = plan.pop("description")
        text = f"{description}\n\n```phyaos-plan\n{json.dumps(plan)}\n```\n"
        original = parse_plan(text)
        waiting = self.workflow.run(original)
        self.assertEqual(waiting["status"], "waiting_approval")
        self.assertEqual(parse_plan(text.replace('"input": 0.0', '"input": 0.0e-400')), original)
        self.assertEqual(parse_plan(text.replace('"input": 0.0', '"input": 125e-3')),
                         parse_plan(text.replace('"input": 0.0', '"input": 0.125')))
        with self.assertRaisesRegex(ValueError, "cannot preserve"):
            parse_plan(text.replace('"input": 0.0', '"input": 1e-400'))

    def test_ambiguous_search_skips_status_guarded_call(self):
        self.publish(4)
        self.publish(5)
        with patch("phyaos.tool_factory.DockerRunner.resolve") as docker:
            state = self.workflow.run(self.plan(versions=(1, 2)))
        self.assertEqual(state["steps"]["search"]["output"]["status"], "ambiguous")
        self.assertEqual(state["steps"]["invoke"]["status"], "skipped")
        docker.assert_not_called()

    def test_approval_cannot_use_receipt_that_is_no_longer_unique(self):
        self.publish(4)
        task = self.plan(versions=(1, 2))
        waiting = self.workflow.run(task)
        self.assertEqual(waiting["status"], "waiting_approval")
        self.publish(5)
        with patch("phyaos.tool_factory.DockerRunner.resolve") as docker:
            state = self.workflow.run(task, approve=("invoke", "reviewer"))
        self.assertEqual(state["steps"]["invoke"]["status"], "failed")
        self.assertIn("unique current match", state["steps"]["invoke"]["attempts"][0]["error"])
        docker.assert_not_called()

    def test_cancellation_during_current_selection_prevents_execution(self):
        from phyaos.tool_discovery import discover_tools

        self.publish(4)
        inputs = self.plan()["steps"][0]["inputs"]
        selected = discover_tools(self.factory.registry, inputs["task"], inputs["input"], allowed=inputs["allowed"])
        cancel = Event()

        def discover(*args, **kwargs):
            result = discover_tools(*args, **kwargs)
            cancel.set()
            return result

        with (patch("phyaos.tool_discovery.discover_tools", side_effect=discover),
              patch("phyaos.tool_factory.DockerRunner.resolve") as docker):
            with self.assertRaises(KeyboardInterrupt):
                run_action("tool-invoke", {**inputs, "selected": selected["selected"]}, self.state_dir / "attempt",
                           self.state_dir, time() + 30, cancel, self.state_dir)
        docker.assert_not_called()

    def test_cancellation_during_release_read_prevents_docker_resolution(self):
        from phyaos.tool_discovery import discover_tools
        from phyaos.tool_registry import ToolRegistry

        self.publish(4)
        inputs = self.plan()["steps"][0]["inputs"]
        report = discover_tools(self.factory.registry, inputs["task"], inputs["input"], allowed=inputs["allowed"])
        cancel = Event()
        read_release = ToolRegistry.get_tool

        def read_then_cancel(registry, name, version):
            release = read_release(registry, name, version)
            cancel.set()
            return release

        with (patch.object(ToolRegistry, "get_tool", new=read_then_cancel),
              patch("phyaos.tool_factory.DockerRunner.resolve") as docker,
              patch("phyaos.tool_factory.run_program", return_value=(4, 0.01)) as program):
            with self.assertRaises(KeyboardInterrupt):
                run_action("tool-invoke", {**inputs, "selected": report["selected"]}, self.state_dir / "attempt",
                           self.state_dir, time() + 30, cancel, self.state_dir)
        docker.assert_not_called()
        program.assert_not_called()
