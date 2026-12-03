from hashlib import sha256
import json
import unittest
from unittest.mock import patch

from phyaos.research_plan import MAX_PLAN_BYTES
from phyaos.research_planning import MAX_EVALUATION_BYTES, adopt_planning_proposal, prepare_planning_request
from phyaos.research_planning import revise_planning_request
from phyaos.research_workflow import ResearchWorkflow, digest


class PlanningRevisionTests(unittest.TestCase):
    def setUp(self):
        self.request = prepare_planning_request(
            "复现二维材料的带隙。", "materials", allowed_actions=["assert-equal", "memory-recall"],
            max_seconds=45, parallelism=2,
        )
        self.request_pin = self.request["request_sha256"]
        self.step = {"id": "gap", "action": "assert-equal", "inputs": {"actual": 1, "expected": 1}}
        self.adoption = self.adopt(self.request, self.step)
        self.plan_pin = self.adoption["plan_sha256"]

    @staticmethod
    def adopt(request, step):
        pin = request["request_sha256"]
        return adopt_planning_proposal(
            request, {"schema_version": 1, "request_sha256": pin, "steps": [step]}, expected_request_sha256=pin,
        )

    def evidence(self, **overrides):
        payload = {"schema_version": 1, "plan_sha256": self.plan_pin,
                   "status": "revise", "feedback": "进一步检查网格收敛。", **overrides}
        return (json.dumps(payload, ensure_ascii=False) + "\n").encode()

    @staticmethod
    def adoption_file(adoption):
        return (json.dumps(adoption, ensure_ascii=False) + "\n").encode()

    def revise(self, feedback_bytes=None, *, request=None, adoption=None, adoption_bytes=None, **options):
        if feedback_bytes is None:
            feedback_bytes = self.evidence()
        if adoption_bytes is None:
            adoption_bytes = self.adoption_file(self.adoption if adoption is None else adoption)
        controls = {
            "expected_request_sha256": self.request_pin, "expected_adoption_sha256": sha256(adoption_bytes).hexdigest(),
            "expected_feedback_sha256": sha256(feedback_bytes).hexdigest(), "remaining_seconds": 10.5,
            "remaining_rounds": 1, **options,
        }
        return revise_planning_request(
            self.request if request is None else request, adoption_bytes, feedback_bytes, **controls,
        )

    def test_revision_is_reproducible_compatible_and_keeps_scope(self):
        raw = self.evidence()
        with patch.object(ResearchWorkflow, "run") as run:
            result = self.revise(raw)
            self.assertEqual(result, self.revise(raw))
        run.assert_not_called()
        self.assertEqual(result, {
            "schema_version": 1, "status": "next_round", "request_sha256": self.request_pin,
            "plan_sha256": self.plan_pin, "adoption_sha256": sha256(self.adoption_file(self.adoption)).hexdigest(),
            "evaluation_sha256": sha256(raw).hexdigest(),
            "remaining_seconds": 10.5, "remaining_rounds": 1, "next_request": result["next_request"],
        })
        child = result["next_request"]
        self.assertEqual((child["max_seconds"], child["project"], child["parallelism"]), (10.5, "materials", 2))
        self.assertEqual(child["actions"], self.request["actions"])
        self.assertTrue(child["goal"].startswith(self.request["goal"]))
        self.assertIn(self.plan_pin, child["goal"])
        self.assertIn("进一步检查网格收敛。", child["goal"])
        self.assertNotEqual(child["request_sha256"], self.request_pin)
        accepted = self.adopt(child, self.step)
        self.assertEqual(accepted["plan"]["max_seconds"], 10.5)
        with self.assertRaisesRegex(ValueError, "outside the allowed list"):
            self.adopt(child, {**self.step, "action": "agent-run"})

    def test_stop_conditions_and_time_cap(self):
        for evidence, seconds, rounds, status in (
            (self.evidence(status="satisfied"), 12, 3, "satisfied"),
            (self.evidence(status="satisfied"), 0, 0, "satisfied"),
            (self.evidence(), 0, 4, "budget_exhausted"),
            (self.evidence(), 12, 0, "budget_exhausted"),
        ):
            with self.subTest(seconds=seconds, rounds=rounds, status=status):
                result = self.revise(evidence, remaining_seconds=seconds, remaining_rounds=rounds)
                self.assertEqual(result["status"], status)
                self.assertIsNone(result["next_request"])
                self.assertEqual((result["remaining_seconds"], result["remaining_rounds"]), (seconds, rounds))
        self.assertEqual(self.revise(remaining_seconds=90000)["next_request"]["max_seconds"], 45)

    def test_all_independent_pins_and_original_file_bytes_are_checked(self):
        raw = self.evidence()
        evaluation_pin = sha256(raw).hexdigest()
        for field in ("expected_request_sha256", "expected_adoption_sha256", "expected_feedback_sha256"):
            with self.subTest(field=field), self.assertRaisesRegex(ValueError, "pin"):
                self.revise(**{field: "0" * 64})
        for altered in (raw.rstrip(), self.evidence(status="satisfied")):
            with self.subTest(altered=altered), self.assertRaisesRegex(ValueError, "pin"):
                self.revise(altered, expected_feedback_sha256=evaluation_pin)
        with self.assertRaisesRegex(ValueError, "plan"):
            self.revise(self.evidence(plan_sha256="0" * 64))
        original = self.adoption_file(self.adoption)
        with self.assertRaisesRegex(ValueError, "pin"):
            self.revise(adoption_bytes=original.rstrip(), expected_adoption_sha256=sha256(original).hexdigest())
        with_bom = b"\xef\xbb\xbf" + original
        self.assertEqual(self.revise(adoption_bytes=with_bom)["adoption_sha256"], sha256(with_bom).hexdigest())
        maximal = original.ljust(MAX_PLAN_BYTES + 3, b" ")
        self.assertEqual(self.revise(adoption_bytes=maximal)["adoption_sha256"], sha256(maximal).hexdigest())
        with self.assertRaisesRegex(ValueError, "bytes.*adoption"):
            self.revise(adoption_bytes=maximal + b" ")

    def test_rejects_repairing_the_same_plan_with_a_wider_request(self):
        wider = prepare_planning_request(
            self.request["goal"], self.request["project"], allowed_actions=["assert-equal", "agent-run"],
            max_seconds=45, parallelism=2,
        )
        relinked = {**self.adoption, "request_sha256": wider["request_sha256"]}
        with self.assertRaisesRegex(ValueError, "adoption.*pin"):
            self.revise(
                request=wider, adoption=relinked, expected_request_sha256=wider["request_sha256"],
                expected_adoption_sha256=sha256(self.adoption_file(self.adoption)).hexdigest(),
            )

    def test_rejects_other_request_or_expanded_adopted_plan(self):
        other = prepare_planning_request(
            self.request["goal"], self.request["project"], allowed_actions=["assert-equal", "agent-run"],
            max_seconds=45, parallelism=2,
        )
        with self.assertRaisesRegex(ValueError, "request"):
            self.revise(adoption={**self.adoption, "request_sha256": other["request_sha256"]})
        edits = (
            {"project": "other-project"}, {"description": "New goal"}, {"parallelism": 3}, {"max_seconds": 46},
            {"steps": [{
                **self.adoption["plan"]["steps"][0], "action": "agent-run", "approval": True,
                "inputs": {"backend": None, "prompt": "Evaluate the result.", "required": []},
            }]},
        )
        for edit in edits:
            plan = {**self.adoption["plan"], **edit}
            pin = digest(plan)
            with self.subTest(edit=edit), self.assertRaisesRegex(ValueError, "request|allowed"):
                self.revise(
                    self.evidence(plan_sha256=pin), adoption={**self.adoption, "plan": plan, "plan_sha256": pin},
                )

    def test_rejects_invalid_and_oversized_evaluator_records(self):
        for raw in (
            b"{ * invalid",
            self.evidence(schema_version=True),
            self.evidence(status="pending"),
            self.evidence(feedback=" "),
            self.evidence(feedback="\0"),
            self.evidence(feedback="测" * 1366),
            self.evidence(extra={}),
            b'{"schema_version":1,' + self.evidence()[1:],
            b" " * (MAX_EVALUATION_BYTES + 1),
        ):
            with self.subTest(raw=raw[:100]), self.assertRaises(ValueError):
                self.revise(raw)
        for controls in ({"remaining_seconds": True}, {"remaining_seconds": float("inf")},
                         {"remaining_seconds": -1}, {"remaining_rounds": True},
                         {"remaining_rounds": 1.5}, {"remaining_rounds": -1}):
            with self.subTest(controls=controls), self.assertRaises(ValueError):
                self.revise(**controls)
