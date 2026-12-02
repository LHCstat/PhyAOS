import json
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest


DEMO = Path(__file__).resolve().parents[1] / "examples" / "tool_factory"


def load_demo_json(filename):
    return json.loads((DEMO / filename).read_text(encoding="utf-8"))


class PeriodicCoordinationExampleTests(unittest.TestCase):
    def test_standalone_script_matches_training_and_holdout_outputs(self):
        cases = load_demo_json("cases.json")
        for case in cases["train"] + cases["holdout"]:
            with self.subTest(case=case["id"]):
                process = subprocess.run(
                    [sys.executable, "-I", "-B", str(DEMO / "tool.py")],
                    input=json.dumps(case["input"]), capture_output=True, text=True, timeout=5,
                )
                self.assertEqual(process.returncode, 0, process.stderr)
                self.assertEqual(json.loads(process.stdout), case["expected"])


@unittest.skipUnless(os.getenv("PHYAOS_DOCKER_TEST_IMAGE"), "no local Docker test image requested")
class LiveToolFactoryTests(unittest.TestCase):
    def setUp(self):
        from phyaos.tool_factory import ToolFactory

        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.factory = ToolFactory(Path(temporary.name))
        self.manifest = load_demo_json("manifest.json")
        self.cases = load_demo_json("cases.json")
        self.image = os.environ["PHYAOS_DOCKER_TEST_IMAGE"]
        self.draft = self.factory.stage(self.manifest, (DEMO / "tool.py").read_bytes())

    def test_qualified_periodic_tool_becomes_callable_after_review(self):
        from phyaos.research_workflow import ResearchWorkflow

        result = self.factory.evaluate(self.draft["draft_id"], self.cases, self.image, timeout=90)
        self.assertEqual(result["status"], "qualified", result)
        self.assertRegex(result["image_id"], r"^sha256:[a-f0-9]{64}$")

        request = {
            "cell_lengths": [6, 8, 10],
            "positions": [[0, 0, 0], [5.5, 0, 0], [0, 0, 9.5], [3, 4, 5]],
            "cutoff": 0.6,
        }
        with self.assertRaises(ValueError):
            self.factory.call(self.manifest["name"], request)

        release = self.factory.publish(
            self.draft["draft_id"], result["evaluation_id"], "docker-test-reviewer", "json-stdio",
        )
        self.assertEqual(release["manifest"], self.manifest)
        directory = self.factory.directory.parent
        request_path = directory / "input.json"
        request_path.write_text(json.dumps(request), encoding="utf-8")
        cmd = [sys.executable, "-m", "phyaos", "--state-dir", str(directory), "tool"]
        allowed = ["--allow", f"{release['name']}@{release['version']}"]
        discovery = subprocess.run(
            [*cmd, "discover", "periodic coordination", str(request_path), *allowed],
            capture_output=True, text=True, encoding="utf-8", timeout=20,
        )
        self.assertEqual(discovery.returncode, 0, discovery.stderr)
        report = json.loads(discovery.stdout)
        self.assertEqual(report["status"], "matched")
        self.assertEqual(report["selected"]["source_sha256"], release["source_sha256"])
        report_path = directory / "discovery.json"
        report_path.write_text(discovery.stdout, encoding="utf-8")
        execution = subprocess.run(
            [*cmd, "invoke", "periodic coordination", str(report_path), str(request_path), *allowed],
            capture_output=True, text=True, encoding="utf-8", timeout=65,
        )
        self.assertEqual(execution.returncode, 0, execution.stderr)
        called = json.loads(execution.stdout)
        self.assertEqual(called["image_id"], result["image_id"])
        self.assertEqual(called["version"], release["version"])
        self.assertEqual(called["output"], {"pairs": [[0, 1], [0, 2]], "coordination_numbers": [2, 1, 1, 0]})

        workflow = ResearchWorkflow(directory)
        inputs = {"task": "periodic coordination", "input": request, "allowed": [[release["name"], release["version"]]]}
        plan = {"schema_version": 1, "description": "Run an approved periodic coordination calculation.",
                "project": "real-tool-check", "max_seconds": 100, "steps": [
                    {"id": "find", "action": "tool-discover", "inputs": inputs},
                    {"id": "invoke", "action": "tool-invoke", "after": ["find"], "approval": True,
                     "when": {"step": "find", "field": "status", "equals": "matched"},
                     "inputs": {**inputs, "selected": {"$step": "find", "field": "selected"}}},
                ]}
        waiting = workflow.run(plan)
        self.assertEqual(waiting["status"], "waiting_approval", waiting)
        self.assertEqual(waiting["steps"]["invoke"]["attempts"], [])
        completed = workflow.run(plan, approve=("invoke", "docker-test-reviewer"))
        self.assertEqual(completed["status"], "succeeded", completed)
        invocation = completed["steps"]["invoke"]
        self.assertEqual(invocation["output"]["output"], called["output"])
        self.assertEqual(invocation["output"]["image_id"], called["image_id"])
        self.assertIn("tool/stdout.log", invocation["attempts"][0]["artifacts"])

    def test_schema_valid_wrong_holdout_label_blocks_publication(self):
        holdout = self.cases["holdout"][0]
        holdout["expected"] = {"pairs": [], "coordination_numbers": [0, 0, 0]}
        result = self.factory.evaluate(self.draft["draft_id"], self.cases, self.image, timeout=90)
        self.assertEqual(result["status"], "rejected", result)
        failures = [check for check in result["checks"] if not check["passed"]]
        self.assertEqual(len(failures), 1, failures)
        failure = failures[0]
        self.assertEqual((failure["split"], failure["id"]), ("holdout", holdout["id"]))
        self.assertIn("differs from the independent expected JSON value", failure["error"])
        self.assertRegex(failure["output_sha256"], r"^[a-f0-9]{64}$")

        with self.assertRaises(ValueError):
            self.factory.publish(
                self.draft["draft_id"], result["evaluation_id"], "docker-test-reviewer", "json-stdio",
            )
        with self.assertRaises(ValueError):
            self.factory.call(self.manifest["name"], holdout["input"])
