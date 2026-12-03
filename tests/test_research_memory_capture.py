import json
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event
from time import time
from unittest import TestCase
from unittest.mock import patch

from phyaos.memory_service import MemoryService
from phyaos.research_workflow import ResearchWorkflow, digest, run_memory_capture, write_json


class ResearchMemoryCaptureTests(TestCase):
    def setUp(self):
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.workflow = ResearchWorkflow(self.root)
        self.memory = MemoryService(self.root)
        self.candidate = {"kind": "fact", "key": "screening-limit", "content": "Independent samples reached 0.25."}

    @staticmethod
    def plan(*steps, project="sample", description="Screening limit for independently sampled controls."):
        return {"schema_version": 1, "project": project, "description": description, "steps": list(steps)}

    def capture(self, candidates=None, **options):
        return {"id": "capture", "action": "memory-capture", "approval": True,
                "inputs": {"candidates": [self.candidate] if candidates is None else candidates}, **options}

    def versions(self, project="sample"):
        return self.memory.inspect(project, "fact", self.candidate["key"])["versions"]

    def assert_missing_candidate(self):
        with self.assertRaisesRegex(ValueError, "does not exist"):
            self.versions()

    @staticmethod
    def preview(state):
        return Path(state["directory"]) / "memory-approvals" / "step-capture.json"

    def test_approved_mock_agent_response_is_recalled_in_a_later_local_workflow(self):
        agent = {"id": "origin-agent", "action": "agent-run", "approval": True,
                 "inputs": {"prompt": "Provide structured screening observations.", "required": [], "backend": "codex"}}
        capture = self.capture({"$step": "origin-agent", "field": "response"}, after=["origin-agent"])
        plan = self.plan(agent, capture)
        permit = {"repo": str(self.root), "base_commit": "a" * 40, "backends": ["codex"],
                  "max_invocations": 1, "include_memory": False, "allow_conditional": False}
        with patch("phyaos.research_workflow.run_research_agent", return_value={
            "status": "succeeded", "response": json.dumps([self.candidate]), "backend": "codex",
        }) as provider:
            first = self.workflow.run(plan, agent_permit=permit)
            self.assertEqual(first["steps"]["origin-agent"]["status"], "waiting_approval")
            provider.assert_not_called()
            waiting = self.workflow.run(plan, approve=("origin-agent", "researcher"), agent_permit=permit)
            self.assertEqual(waiting["steps"]["capture"]["status"], "waiting_approval")
            self.assert_missing_candidate()
            preview_path = self.preview(waiting)
            preview = json.loads(preview_path.read_text(encoding="utf-8"))
            preview_hash = waiting["steps"]["capture"]["memory_request_sha256"]
            self.assertEqual(digest(preview), preview_hash)
            self.assertEqual(preview["project"], "sample")
            self.assertEqual(preview["run_id"], waiting["run_id"])
            self.assertEqual(preview["step_id"], "capture")
            self.assertEqual(preview["candidates"], [self.candidate])
            self.assertEqual(preview["origin"]["step_id"], "origin-agent")
            self.assertEqual(preview["origin"]["field"], "response")
            self.assertEqual(preview["origin"]["output_sha256"],
                             waiting["steps"]["origin-agent"]["attempts"][-1]["output_sha256"])
            self.assertTrue(preview["origin"]["artifact"].endswith("/agent-result.json"))
            self.assertIn("memory-approvals/step-capture.json",
                          (Path(waiting["directory"]) / "report.md").read_text(encoding="utf-8"))
            completed = self.workflow.run(plan, approve=("capture", "researcher"), agent_permit=permit)
            self.assertEqual(self.workflow.run(plan, agent_permit=permit), completed)
        provider.assert_called_once()
        self.assertEqual(completed["status"], "succeeded")
        self.assertEqual(completed["steps"]["capture"]["output"]["request_sha256"], preview_hash)
        entry, = self.versions()
        self.assertEqual(entry["trust"], "unverified")
        self.assertEqual([source["source"] for source in entry["sources"]], [
            f"run:{waiting['run_id']}#research/{waiting['run_id']}/memory-approvals/step-capture.json",
        ])
        self.assertNotIn(self.candidate["content"],
                         (Path(waiting["directory"]) / "memory-context.json").read_text(encoding="utf-8"))
        for project, visible in (("sample", True), ("elsewhere", False)):
            lookup = {"id": "lookup", "action": "memory-recall", "inputs": {"project": project, "query": "screening"}}
            observed = self.workflow.run(self.plan(lookup, project=project))
            self.assertEqual(observed["status"], "succeeded")
            output = observed["steps"]["lookup"]["output"]["markdown"]
            self.assertEqual(self.candidate["content"] in output, visible)

    def test_literal_capture_requires_approval_and_validates_the_whole_batch(self):
        with self.assertRaisesRegex(ValueError, "requires approval"):
            self.workflow.run(self.plan(self.capture(approval=False)))
        invalid = [
            [self.candidate, {**self.candidate, "source": "external"}],
            [{**self.candidate, "project": "elsewhere"}],
            [{**self.candidate, "verification": {"reviewer": "provider"}}],
            [{**self.candidate, "kind": "opinion"}],
            [{**self.candidate, "content": "x" * 3001}],
            [self.candidate] * 65,
            '[{"kind":"fact","kind":"fact","key":"duplicate","content":"text"}]',
            'Note: [{"kind":"fact","key":"text","content":"text"}]',
            '[{"kind":"fact","key":"text","content":"\\ud800"}]',
            " " * (1 << 20) + "[]",
        ]
        for index, candidates in enumerate(invalid):
            with self.subTest(index=index):
                state = self.workflow.run(self.plan(self.capture(candidates), description=f"Bad batch {index}"))
                self.assertEqual(state["steps"]["capture"]["status"], "failed")
                self.assertEqual(state["steps"]["capture"]["attempts"], [])
                self.assertFalse(self.preview(state).exists())
                self.assert_missing_candidate()

    def test_edited_preview_never_inherits_prior_approval(self):
        plan = self.plan(self.capture())
        waiting = self.workflow.run(plan)
        path = self.preview(waiting)
        snapshot = json.loads(path.read_text(encoding="utf-8"))
        self.assertEqual(snapshot["origin"]["plan_sha256"], waiting["plan_sha256"])
        self.assertTrue(snapshot["origin"]["artifact"].endswith("/plan.json"))
        path.write_text(json.dumps({**snapshot, "project": "elsewhere"}), encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "Stored memory approval request"):
            self.workflow.run(plan, approve=("capture", "researcher"))
        self.assert_missing_candidate()

    def test_capture_approval_requires_the_genuine_archived_agent_result(self):
        agent = {"id": "origin-agent", "action": "agent-run", "approval": True,
                 "inputs": {"prompt": "Provide structured screening observations.", "required": [], "backend": "codex"}}
        capture = self.capture({"$step": "origin-agent", "field": "response"}, after=["origin-agent"])
        permit = {"repo": str(self.root), "base_commit": "a" * 40, "backends": ["codex"],
                  "max_invocations": 1, "include_memory": False, "allow_conditional": False}
        for tamper in ("checkpoint-output", "remove-archive-binding"):
            with self.subTest(tamper=tamper):
                plan = self.plan(agent, capture, description=f"Verify structured memory source, {tamper}.")
                with patch("phyaos.research_workflow.run_research_agent", return_value={
                    "status": "succeeded", "response": json.dumps([self.candidate]), "backend": "codex",
                }) as provider:
                    self.workflow.run(plan, agent_permit=permit)
                    waiting = self.workflow.run(plan, approve=("origin-agent", "researcher"), agent_permit=permit)
                provider.assert_called_once()
                path = self.preview(waiting)
                preview = json.loads(path.read_text(encoding="utf-8"))
                parent = waiting["steps"]["origin-agent"]
                if tamper == "checkpoint-output":
                    forged = {**self.candidate, "content": "A claim never emitted by the Agent."}
                    parent["output"]["response"] = json.dumps([forged])
                    parent["attempts"][-1]["output_sha256"] = digest(parent["output"])
                    preview["candidates"] = [forged]
                    preview["origin"]["output_sha256"] = digest(parent["output"])
                else:
                    parent["attempts"][-1]["artifacts"].pop("agent-result.json")
                    preview["origin"].pop("artifact_sha256")
                    preview["origin"]["artifact"] = f"research/{waiting['run_id']}/state.json"
                waiting["steps"]["capture"]["memory_request_sha256"] = digest(preview)
                checkpoint = Path(waiting["directory"]) / "state.json"
                write_json(checkpoint, waiting)
                write_json(path, preview)
                with self.assertRaisesRegex(ValueError, "Archived Agent output"):
                    self.workflow.run(plan, approve=("capture", "researcher"), agent_permit=permit)
                stored = json.loads(checkpoint.read_text(encoding="utf-8"))
                self.assertNotIn("approved_by", stored["steps"]["capture"])
                self.assert_missing_candidate()

    def test_missing_checkpoint_request_digest_is_rejected(self):
        plan = self.plan(self.capture())
        waiting = self.workflow.run(plan)
        checkpoint = Path(waiting["directory"]) / "state.json"
        saved = json.loads(checkpoint.read_text(encoding="utf-8"))
        del saved["steps"]["capture"]["memory_request_sha256"]
        write_json(checkpoint, saved)
        with self.assertRaisesRegex(ValueError, "Stored memory approval request"):
            self.workflow.run(plan, approve=("capture", "researcher"))
        self.assert_missing_candidate()

    def test_single_archived_agent_candidate_keeps_the_same_approval_and_source_binding(self):
        agent = {"id": "origin-agent", "action": "agent-run", "approval": True,
                 "inputs": {"prompt": "Report one observation.", "required": [], "backend": "claude"}}
        plan = self.plan(agent, self.capture({"$step": "origin-agent", "field": "response"}, after=["origin-agent"]))
        permit = {"repo": str(self.root), "base_commit": "a" * 40, "backends": ["claude"],
                  "max_invocations": 1, "include_memory": False, "allow_conditional": False}
        response = json.dumps(self.candidate)
        with patch("phyaos.research_workflow.run_research_agent", return_value={
            "status": "succeeded", "response": response, "backend": "claude",
        }) as provider:
            initialized = self.workflow.run(plan, agent_permit=permit)
            self.assertEqual(initialized["steps"]["origin-agent"]["status"], "waiting_approval")
            waiting = self.workflow.run(plan, approve=("origin-agent", "researcher"), agent_permit=permit)
            self.assertEqual(waiting["steps"]["capture"]["status"], "waiting_approval")
            self.assert_missing_candidate()
            preview = json.loads(self.preview(waiting).read_text(encoding="utf-8"))
            self.assertEqual(preview["candidates"], [self.candidate])
            attempt = waiting["steps"]["origin-agent"]["attempts"][-1]
            self.assertEqual(preview["origin"]["artifact_sha256"], attempt["artifacts"]["agent-result.json"])
            recorded = json.loads((Path(waiting["directory"]) / attempt["directory"] / "agent-result.json")
                                  .read_text(encoding="utf-8"))
            self.assertEqual(recorded["response"], response)
            completed = self.workflow.run(plan, approve=("capture", "researcher"), agent_permit=permit)
        provider.assert_called_once()
        self.assertEqual(completed["status"], "succeeded")
        entry, = self.versions()
        self.assertEqual(entry["content"], self.candidate["content"])
        self.assertEqual(entry["trust"], "unverified")

    def test_cancellation_during_transaction_rolls_back_the_batch(self):
        waiting = self.workflow.run(self.plan(self.capture()))
        request = json.loads(self.preview(waiting).read_text(encoding="utf-8"))
        cancel = Event()
        original = self.memory.store._remember_entry

        def remember_then_cancel(*args, **kwargs):
            result = original(*args, **kwargs)
            cancel.set()
            return result

        with patch("phyaos.memory.MemoryStore._remember_entry", side_effect=remember_then_cancel):
            with self.assertRaises(KeyboardInterrupt):
                run_memory_capture(request, self.root / "attempt", self.root, time() + 30, cancel)
        self.assert_missing_candidate()

    def test_interrupted_checkpoint_retry_keeps_one_sourced_observation(self):
        plan = self.plan(self.capture(attempts=2))
        waiting = self.workflow.run(plan)

        def lose_result_checkpoint(path, value):
            if path.name == "state.json" and value["steps"]["capture"]["status"] == "succeeded":
                raise OSError("Interrupted after database commit")
            return write_json(path, value)

        with patch("phyaos.research_workflow.write_json", side_effect=lose_result_checkpoint):
            with self.assertRaisesRegex(OSError, "Interrupted after database commit"):
                self.workflow.run(plan, approve=("capture", "researcher"))
        self.assertEqual(len(self.versions()), 1)
        interrupted = self.workflow.run(plan)
        self.assertEqual(interrupted["steps"]["capture"]["status"], "interrupted")
        completed = self.workflow.run(plan, retry_interrupted="capture")
        self.assertEqual(completed["status"], "succeeded")
        step = completed["steps"]["capture"]
        self.assertEqual(step["memory_request_sha256"], waiting["steps"]["capture"]["memory_request_sha256"])
        self.assertEqual((step["output"]["recorded"], step["output"]["duplicates"]), (0, 1))
        entry, = self.versions()
        self.assertEqual(len(entry["sources"]), 1)
