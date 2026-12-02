from contextlib import redirect_stdout
from dataclasses import asdict
from io import StringIO
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from phyaos.__main__ import main
from phyaos.memory import MemoryStore
from phyaos.research_local_actions import LOCAL_ACTION_INPUTS, prepare_local_action
from phyaos.runtime import Result, SCHEMA_VERSION, write_json


class ResearchLocalActionTests(unittest.TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        root = Path(directory.name)
        self.attempt = root / "attempt"
        self.state = root / "state"
        self.attempt.mkdir()
        self.state.mkdir()

    def prepare(self, action, inputs):
        return prepare_local_action(action, inputs, self.attempt, self.state)

    def invoke(self, action, inputs):
        state, arguments = self.prepare(action, inputs)
        stream = StringIO()
        with redirect_stdout(stream):
            code = main(["--state-dir", str(state), *arguments])
        self.assertEqual(code, 0)
        return json.loads(stream.getvalue())

    def test_memory_recall_uses_shared_state_and_returns_an_object(self):
        store = MemoryStore(self.state)
        store.remember("lab", "fact", "check", "Result confirmed", "test memory fixture")
        output = self.invoke("memory-recall", {"project": "lab", "query": "confirmed"})
        self.assertEqual(output["entries"][0]["key"], "check")
        self.assertEqual(output["project"], "lab")
        output = self.invoke("memory-recall", {"project": "--help", "query": "--format=markdown"})
        self.assertEqual(output["project"], "--help")
        self.assertEqual(output["entries"], [])
        self.assertEqual(self.invoke("memory-recall", {"project": "lab", "query": None})["project"], "lab")

    def test_skill_capture_freezes_unicode_evidence_in_attempt_state(self):
        evidence = "测量失败\nCheck the derivative"
        output = self.invoke("skill-capture", {"name": "check-derivative", "evidence": evidence})
        self.assertEqual(output["evidence"], evidence)
        self.assertEqual((self.attempt / "action-input.txt").read_text(encoding="utf-8"), evidence)
        case = Path("skills", "cases", "check-derivative", f"{output['case_id']}.json")
        self.assertTrue((self.attempt / "module" / case).is_file())
        self.assertFalse((self.state / case).exists())

    def test_tool_call_pins_release_and_freezes_any_json_value(self):
        inputs = {"name": "published-tool", "version": 2, "input": ["参考", None, False, 7]}
        state, arguments = self.prepare("tool-call", inputs)
        source = self.attempt / "action-input.json"
        self.assertEqual(state, self.state)
        self.assertEqual(arguments, ["tool", "call", "published-tool", str(source), "--version", "2"])
        self.assertEqual(json.loads(source.read_text(encoding="utf-8")), inputs["input"])
        with self.assertRaises(FileExistsError):
            self.prepare("tool-call", {**inputs, "input": "changed"})
        self.assertEqual(json.loads(source.read_text(encoding="utf-8")), inputs["input"])

    def test_runtime_show_reuses_the_local_result_reader(self):
        run_id = "1a" * 16
        directory = self.state / run_id
        directory.mkdir()
        result = Result(SCHEMA_VERSION, run_id, "codex", "succeeded", "2026-12-02T00:00:00Z")
        write_json(directory / "result.json", asdict(result))
        self.assertEqual(self.invoke("runtime-show", {"run_id": run_id}), asdict(result))

    def test_rejects_actions_outside_the_table_and_extra_fields(self):
        self.assertEqual(set(LOCAL_ACTION_INPUTS), {"memory-recall", "skill-capture", "tool-call", "runtime-show"})
        for action, inputs in (
            ("tool-propose", {}),
            ("tool-call", {"name": "approved", "input": {}}),
            ("tool-call", {"name": "approved", "version": 1, "input": {}, "image": "new-image"}),
            ("runtime-show", ["abc"]),
        ):
            with self.subTest(action=action, inputs=inputs), self.assertRaises(ValueError):
                self.prepare(action, inputs)

    def test_rejects_invalid_values_before_freezing_inputs(self):
        tool = {"name": "approved", "version": 1, "input": None}
        for action, inputs in (
            ("memory-recall", {"project": "", "query": None}),
            ("memory-recall", {"project": "lab\0other", "query": ""}),
            ("memory-recall", {"project": "lab", "query": 4}),
            ("skill-capture", {"name": "../escape", "evidence": "valid"}),
            ("skill-capture", {"name": "demo", "evidence": "  "}),
            ("tool-call", {**tool, "name": "--help"}),
            ("tool-call", {**tool, "version": True}),
            ("tool-call", {**tool, "version": 0}),
            ("tool-call", {**tool, "version": 2**63}),
            ("tool-call", {**tool, "input": float("nan")}),
            ("tool-call", {**tool, "input": {3: "numeric keys are not JSON"}}),
            ("tool-call", {**tool, "input": (1, 2)}),
            ("runtime-show", {"run_id": r"..\escape"}),
        ):
            with self.subTest(action=action, inputs=inputs), self.assertRaises(ValueError):
                self.prepare(action, inputs)
        self.assertEqual(list(self.attempt.iterdir()), [])
