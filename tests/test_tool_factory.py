from contextlib import redirect_stdout
from importlib.util import find_spec
import io
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch


MANIFEST = {
    "schema_version": 1, "name": "physical-double", "description": "Double a scalar measurement.",
    "input_schema": {"type": "number"}, "output_schema": {"type": "number"},
    "permissions": ["json-stdio"],
}
SOURCE = b"import json, sys\nprint(json.dumps(2 * json.load(sys.stdin)))\n"
CASES = {"schema_version": 1, "train": [{"id": "a", "input": 2, "expected": 4}],
         "holdout": [{"id": "b", "input": 13, "expected": 26}]}
IMAGE_ID = "sha256:" + "4" * 64


class ToolCommandTests(unittest.TestCase):
    def test_cli_displays_the_tool_command_help_without_optional_dependencies(self):
        from phyaos.__main__ import main

        output = io.StringIO()
        with redirect_stdout(output), self.assertRaises(SystemExit) as error:
            main(["tool", "--help"])
        self.assertEqual(error.exception.code, 0)
        self.assertIn("publish", output.getvalue())


@unittest.skipUnless(find_spec("jsonschema"), "install the tools extra")
class ToolFactoryTests(unittest.TestCase):
    def test_stage_cli_returns_a_draft_without_adding_it_to_discovery(self):
        from phyaos.__main__ import main

        with TemporaryDirectory() as temporary:
            root = Path(temporary)
            manifest = root / "manifest.json"
            source = root / "tool.py"
            manifest.write_text(json.dumps(MANIFEST), encoding="utf-8")
            source.write_bytes(SOURCE)
            command = ["--state-dir", temporary, "tool"]
            result = io.StringIO()
            with redirect_stdout(result):
                status = main([*command, "stage", str(manifest), str(source)])
            self.assertEqual(status, 0)
            self.assertEqual(json.loads(result.getvalue())["status"], "draft")
            result = io.StringIO()
            with redirect_stdout(result):
                status = main([*command, "list"])
            self.assertEqual(status, 0)
            self.assertEqual(json.loads(result.getvalue())["tools"], [])

    def test_holdout_labels_stay_out_of_container_and_call_uses_validated_image(self):
        from phyaos.tool_factory import ToolFactory

        with TemporaryDirectory() as temporary:
            factory = ToolFactory(Path(temporary))
            draft = factory.stage(MANIFEST, SOURCE)
            runner = SimpleNamespace(image_id=IMAGE_ID)
            requests = []

            def execute(code, filename, request, logs, remaining, cancel, actual_runner, **kwargs):
                self.assertEqual(code, SOURCE)
                self.assertEqual(filename, "tool.py")
                self.assertIs(actual_runner, runner)
                self.assertIs(type(request), int)
                self.assertGreater(remaining(), 0)
                requests.append(request)
                return request * 2, 0.01

            with patch("phyaos.tool_factory.DockerRunner.resolve", return_value=runner) as resolve:
                with patch("phyaos.tool_factory.run_program", side_effect=execute):
                    with self.assertRaises(ValueError):
                        factory.call(MANIFEST["name"], 59)
                    test = factory.evaluate(draft["draft_id"], CASES, "demo:latest")
                    self.assertEqual(test["status"], "qualified")
                    release = factory.publish(draft["draft_id"], test["evaluation_id"], "test-reviewer", "json-stdio")
                    used = factory.call(MANIFEST["name"], 59, version=release["version"])
            self.assertEqual(requests, [2, 13, 59])
            self.assertEqual([item.args[0] for item in resolve.call_args_list], ["demo:latest", IMAGE_ID])
            self.assertEqual(used["output"], 118)

    def test_propose_freezes_interface_without_receiving_train_or_holdout_labels(self):
        from phyaos.runtime import git
        from phyaos.tool_factory import ToolFactory

        def agent(task, *, base_commit):
            self.assertEqual(task.permission, "workspace-write")
            self.assertEqual(git(task.repo, "ls-tree", "--name-only", base_commit).splitlines(),
                             ["manifest.json", "tool.py"])
            contract = (task.repo / "manifest.json").read_text(encoding="utf-8")
            self.assertNotIn("expected", contract)
            self.assertNotIn("holdout", contract)
            self.assertEqual(json.loads(contract)["name"], "physical-double")
            task.repo.joinpath("tool.py").write_bytes(SOURCE)
            return SimpleNamespace(run_id="agent-fixture", status="succeeded", error=None, worktree=str(task.repo))

        with TemporaryDirectory() as temporary:
            factory = ToolFactory(Path(temporary))
            with patch("phyaos.tool_factory.Runtime.run", side_effect=agent):
                result = factory.propose(MANIFEST, "Compute a bounded scalar relationship.", "claude")
            self.assertEqual(result["status"], "draft")
            self.assertEqual(result["origin"], "agent")
            self.assertEqual(result["agent_run_id"], "agent-fixture")
            with self.assertRaises(ValueError):
                factory.call(MANIFEST["name"], 42)


if __name__ == "__main__":
    unittest.main()
