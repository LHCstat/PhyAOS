import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from phyaos.research_planning import adopt_planning_proposal, prepare_planning_request, validate_adopted_plan
from phyaos.research_workflow import ResearchWorkflow, digest


class AssistedPlanningTests(unittest.TestCase):
    def setUp(self):
        self.goal = "比较两种二维材料的带隙。"
        self.request = self.prepare()

    def prepare(self, allowed_actions=("memory-recall", "assert-equal", "agent-run")):
        return prepare_planning_request(
            self.goal, "materials", allowed_actions=allowed_actions, max_seconds=45, parallelism=2,
        )

    def proposal(self, *steps):
        return {"schema_version": 1, "request_sha256": self.request["request_sha256"], "steps": list(steps)}

    def adopt(self, proposal, *, request=None, pin=None):
        if request is None:
            request = self.request
        if pin is None:
            pin = self.request["request_sha256"]
        return adopt_planning_proposal(request, proposal, expected_request_sha256=pin)

    @staticmethod
    def assert_step():
        return {"id": "comparison", "action": "assert-equal", "inputs": {"actual": 1, "expected": 1}}

    def test_request_commits_goal_controls_and_only_explicit_action_metadata(self):
        request = self.request
        self.assertEqual(request, json.loads(json.dumps(request)))
        self.assertEqual(request, self.prepare(("assert-equal", "agent-run", "memory-recall")))
        self.assertEqual(request["goal"], self.goal)
        self.assertEqual((request["max_seconds"], request["parallelism"]), (45, 2))
        self.assertEqual(request["actions"], [
            {"name": "agent-run", "input_fields": ["backend", "prompt", "required"], "approval_required": True},
            {"name": "assert-equal", "input_fields": ["actual", "expected"], "approval_required": False},
            {"name": "memory-recall", "input_fields": ["project", "query"], "approval_required": False},
        ])
        self.assertEqual(request["request_sha256"], digest({key: value for key, value in request.items()
                                                           if key != "request_sha256"}))

    def test_adoption_returns_a_bound_normalized_plan_without_running_it(self):
        proposal = self.proposal(
            {**self.assert_step(), "after": ["a-first"]},
            {**self.assert_step(), "id": "a-first"},
        )
        with patch.object(ResearchWorkflow, "run") as run:
            adopted = self.adopt(proposal)
        run.assert_not_called()
        self.assertEqual(adopted["request_sha256"], self.request["request_sha256"])
        self.assertEqual(adopted["proposal_sha256"], digest(proposal))
        plan = adopted["plan"]
        self.assertEqual(adopted["plan_sha256"], digest(plan))
        self.assertEqual((plan["description"], plan["project"], plan["max_seconds"], plan["parallelism"]),
                         (self.goal, "materials", 45, 2))
        self.assertEqual([step["id"] for step in plan["steps"]], ["a-first", "comparison"])
        proposal["steps"][0]["inputs"]["actual"] = 9
        self.assertEqual(plan["steps"][1]["inputs"]["actual"], 1)
        with TemporaryDirectory() as temporary:
            result = ResearchWorkflow(Path(temporary)).run(plan)
        self.assertEqual(result["status"], "succeeded")
        self.assertEqual(result["plan_sha256"], adopted["plan_sha256"])

    def test_rejects_altered_request_constraints_and_proposal_bindings(self):
        proposal = self.proposal(self.assert_step())
        with self.assertRaisesRegex(ValueError, "pin"):
            self.adopt(proposal, pin="0" * 64)
        edited = {**self.request, "max_seconds": 100}
        with self.assertRaises(ValueError):
            self.adopt(proposal, request=edited)
        other = prepare_planning_request(
            self.goal, "materials", allowed_actions=["assert-equal"], max_seconds=100, parallelism=2,
        )
        with self.assertRaisesRegex(ValueError, "pin"):
            self.adopt({**proposal, "request_sha256": other["request_sha256"]}, request=other)
        with self.assertRaisesRegex(ValueError, "request"):
            self.adopt({**proposal, "request_sha256": "0" * 64})
        for field, value in (("max_seconds", 600), ("parallelism", 16), ("project", "other-project")):
            with self.subTest(field=field), self.assertRaises(ValueError):
                self.adopt({**proposal, field: value})

    def test_adopted_plan_verifier_requires_exact_plan_binding(self):
        adoption = self.adopt(self.proposal(self.assert_step()))
        pin = adoption["plan_sha256"]
        self.assertEqual(validate_adopted_plan(adoption, expected_plan_sha256=pin), adoption["plan"])
        with self.assertRaisesRegex(ValueError, "pin"):
            validate_adopted_plan(adoption, expected_plan_sha256="0" * 64)
        changed = {**adoption, "plan": {**adoption["plan"], "max_seconds": 50}}
        with self.assertRaisesRegex(ValueError, "pin"):
            validate_adopted_plan({**changed, "plan_sha256": digest(changed["plan"])}, expected_plan_sha256=pin)
        with self.assertRaisesRegex(ValueError, "canonical"):
            validate_adopted_plan({**adoption, "plan": {**adoption["plan"], "max_seconds": 45.0}},
                                  expected_plan_sha256=pin)
        with self.assertRaisesRegex(ValueError, "proposal_sha256"):
            validate_adopted_plan({**adoption, "proposal_sha256": "invalid"}, expected_plan_sha256=pin)
        with self.assertRaisesRegex(ValueError, "fields"):
            validate_adopted_plan({**adoption, "extra": 1}, expected_plan_sha256=pin)

    def test_rejects_invalid_catalog_budget_and_json_data(self):
        for allowed in ([], ["missing-action"], ["assert-equal", "assert-equal"], "assert-equal"):
            with self.subTest(allowed=allowed), self.assertRaises(ValueError):
                self.prepare(allowed)
        for control in (True, float("inf"), 0):
            with self.subTest(control=control), self.assertRaises(ValueError):
                prepare_planning_request(self.goal, "materials", allowed_actions=["assert-equal"],
                                         max_seconds=control, parallelism=1)
        for invalid in (float("nan"), (1, 2), {1: 2}):
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                self.adopt(self.proposal({**self.assert_step(), "inputs": {"actual": invalid, "expected": 1}}))

    def test_rejects_unapproved_or_unregistered_actions_and_invalid_dags(self):
        auto = {"id": "candidate", "action": "autoresearch-score", "inputs": {}}
        with self.assertRaisesRegex(ValueError, "allowed"):
            self.adopt(self.proposal(auto))
        with self.assertRaisesRegex(ValueError, "unexpected inputs"):
            self.adopt(self.proposal({**self.assert_step(), "inputs": {"actual": 1}}))
        with self.assertRaisesRegex(ValueError, "dependency cycle"):
            self.adopt(self.proposal({**self.assert_step(), "after": ["comparison"]}))
        foreign = {"id": "recall", "action": "memory-recall", "inputs": {"project": "other", "query": None}}
        with self.assertRaisesRegex(ValueError, "own project"):
            self.adopt(self.proposal(foreign))
        agent = {"id": "agent", "action": "agent-run", "inputs": {"prompt": "Help", "backend": None, "required": []}}
        with self.assertRaisesRegex(ValueError, "explicit approval"):
            self.adopt(self.proposal(agent))
        plan = self.adopt(self.proposal({**agent, "approval": True}))["plan"]
        with TemporaryDirectory() as temporary, self.assertRaisesRegex(ValueError, "permit"):
            ResearchWorkflow(Path(temporary)).run(plan)
