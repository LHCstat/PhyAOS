from hashlib import sha256
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from phyaos.research_plan import MAX_PLAN_BYTES
from phyaos.research_planning import adopt_planning_proposal, prepare_planning_request, revise_planning_request
from phyaos.research_planning_session import init_planning_session, revise_planning_session
from phyaos.research_workflow import ACTIONS, canonical, digest
from phyaos.skill_evolution import file_lock


class ResearchPlanningSessionTests(TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.session = Path(directory.name) / "session.json"
        self.request = prepare_planning_request(
            "Verify an independent observation.", "sample",
            allowed_actions=["assert-equal"], max_seconds=30, parallelism=1,
        )

    def init(self, rounds=3, budget=60, request=None):
        request = self.request if request is None else request
        with patch("phyaos.research_planning_session.time_ns", return_value=1_000_000_000_000):
            return init_planning_session(
                self.session, request, expected_request_sha256=request["request_sha256"],
                max_seconds=budget, max_rounds=rounds,
            )

    @staticmethod
    def evidence(request, status):
        pin = request["request_sha256"]
        proposal = {"schema_version": 1, "request_sha256": pin, "steps": [
            {"id": "check", "action": "assert-equal", "inputs": {"actual": 1, "expected": 1}},
        ]}
        adoption = adopt_planning_proposal(request, proposal, expected_request_sha256=pin)
        feedback = {"schema_version": 1, "plan_sha256": adoption["plan_sha256"],
                    "status": status, "feedback": "Recheck using an independent batch."}
        return json.dumps(adoption).encode("utf-8"), json.dumps(feedback).encode("utf-8")

    def revise(self, seconds, *, request=None, status="revise", **pins):
        request = self.request if request is None else request
        adoption, feedback = self.evidence(request, status)
        options = {"expected_request_sha256": request["request_sha256"],
                   "expected_adoption_sha256": sha256(adoption).hexdigest(),
                   "expected_feedback_sha256": sha256(feedback).hexdigest(), **pins}
        samples = seconds if isinstance(seconds, tuple) else (seconds, seconds)
        with patch("phyaos.research_planning_session.time_ns",
                   side_effect=[value * 1_000_000_000 for value in samples]):
            return revise_planning_session(self.session, request, adoption, feedback, **options)

    def test_rounds_and_wall_deadline_persist_through_retry(self):
        self.init()
        first = self.revise(1045)
        self.assertEqual((first["remaining_seconds"], first["remaining_rounds"]), (15, 2))
        self.assertEqual(first["next_request"]["max_seconds"], 15)
        checkpoint = self.session.read_bytes()
        self.assertEqual(self.revise(1054), first)
        self.assertEqual(self.session.read_bytes(), checkpoint)
        self.init()
        self.assertEqual(self.session.read_bytes(), checkpoint)
        second = self.revise(1055, request=first["next_request"])
        self.assertEqual((second["remaining_seconds"], second["remaining_rounds"]), (5, 1))
        third = self.revise(1057, request=second["next_request"])
        self.assertEqual((third["status"], third["remaining_rounds"]), ("budget_exhausted", 0))
        self.assertEqual(self.revise(1058, request=second["next_request"]), third)

    def test_expiration_checks_evidence_before_retaining_terminal_result(self):
        self.init()
        snapshot = self.session.read_bytes()
        with self.assertRaisesRegex(ValueError, "evaluation.*pin"):
            self.revise(1060, expected_feedback_sha256="a" * 64)
        self.assertEqual(self.session.read_bytes(), snapshot)
        result = self.revise(1060)
        self.assertEqual((result["status"], result["remaining_seconds"]), ("budget_exhausted", 0))
        self.assertEqual(self.revise(1070), result)
        with self.assertRaisesRegex(ValueError, "already recorded"):
            self.revise(1070, status="satisfied")

    def test_evidence_validation_crossing_the_deadline_cannot_issue_a_request(self):
        self.init()
        result = self.revise((1058, 1060))
        self.assertEqual((result["status"], result["remaining_seconds"]), ("budget_exhausted", 0))
        self.assertIsNone(result["next_request"])
        self.assertEqual(json.loads(self.session.read_bytes())["last_observed_unix_ns"], 1_060_000_000_000)
        self.assertEqual(self.revise(1061), result)

    def test_initialization_rejects_a_round_limit_that_can_overflow_the_ledger(self):
        with self.assertRaisesRegex(ValueError, "rounds"):
            self.init(rounds=10**3299)
        self.assertFalse(self.session.exists())

    def test_next_request_at_maximum_size_persists_and_replays(self):
        def request_for(goal):
            return prepare_planning_request(goal, "sample", allowed_actions=sorted(ACTIONS),
                                            max_seconds=30, parallelism=1)

        sample = request_for("x")
        adoption, feedback = self.evidence(sample, "revise")
        result = revise_planning_request(
            sample, adoption, feedback, expected_request_sha256=sample["request_sha256"],
            expected_adoption_sha256=sha256(adoption).hexdigest(), expected_feedback_sha256=sha256(feedback).hexdigest(),
            remaining_seconds=55, remaining_rounds=9999,
        )
        request = request_for("x" * (MAX_PLAN_BYTES - len(canonical(result["next_request"])) + 1))
        self.init(rounds=10000, request=request)
        result = self.revise(1005, request=request)
        self.assertEqual(len(canonical(result["next_request"])), MAX_PLAN_BYTES)
        self.assertEqual(self.revise(1006, request=request), result)

    def test_refuses_an_oversized_write_before_replacing_the_session(self):
        self.init()
        snapshot = self.session.read_bytes()
        with patch("phyaos.research_planning_session._MAX_SESSION_BYTES", len(snapshot)), self.assertRaisesRegex(
            ValueError, "write byte limit",
        ):
            self.revise(1005)
        self.assertEqual(self.session.read_bytes(), snapshot)
        self.assertEqual(self.revise(1005)["status"], "next_round")

    def test_other_request_backwards_clock_and_expanded_restart_are_rejected(self):
        self.init()
        round_one = self.revise(1010)
        round_two = self.revise(1011, request=round_one["next_request"])
        snapshot = self.session.read_bytes()
        with self.assertRaisesRegex(ValueError, "current.*request"):
            self.revise(1012)
        with self.assertRaisesRegex(ValueError, "clock"):
            self.revise(1009, request=round_two["next_request"])
        with self.assertRaisesRegex(ValueError, "already exists"):
            self.init(rounds=4)
        self.assertEqual(self.session.read_bytes(), snapshot)

    def test_locked_and_inadvertently_edited_session_are_not_advanced(self):
        self.init()
        lock = self.session.with_name(f".{self.session.name}.lock")
        with file_lock(lock), self.assertRaisesRegex(OSError, "locked"):
            self.revise(1005)
        contents = json.loads(self.session.read_bytes())
        self.assertEqual(contents["completed_rounds"], 0)
        contents["deadline_unix_ns"] += 1_000_000_000
        self.session.write_text(json.dumps(contents), encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "checksum"):
            self.revise(1005)

    def test_rejects_an_invalid_checksummed_revision(self):
        self.init()
        contents = json.loads(self.session.read_bytes())
        contents.pop("session_sha256")
        contents["last_revision"] = {}
        contents["session_sha256"] = digest(contents)
        self.session.write_text(json.dumps(contents), encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "revision"):
            self.revise(1005)

    def test_rejects_excessive_session_json_nesting_as_invalid_input(self):
        self.init()
        truncated_ledger = '{"last_revision":' + "[" * 15000 + "null" + "]" * 15000 + "}"
        self.session.write_text(truncated_ledger, encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "session JSON is nested too deeply"):
            self.revise(1005)

    def test_cli_writes_and_reopens_a_planning_session(self):
        request_path = self.session.with_name("request.json")
        adoption_path = self.session.with_name("adoption.json")
        evaluation_path = self.session.with_name("evaluation.json")
        request_path.write_text(json.dumps(self.request), encoding="utf-8")
        adoption, evaluation = self.evidence(self.request, "satisfied")
        adoption_path.write_bytes(adoption)
        evaluation_path.write_bytes(evaluation)
        base = [sys.executable, "-m", "phyaos", "research-plan"]
        request_pin = self.request["request_sha256"]
        subprocess.check_output([
            *base, "init-session", str(self.session), str(request_path), "--request-sha256", request_pin,
            "--max-seconds", "60", "--max-rounds", "2",
        ], timeout=20)
        result = json.loads(subprocess.check_output([
            *base, "revise-session", str(self.session), str(request_path), str(adoption_path), str(evaluation_path),
            "--request-sha256", request_pin, "--adoption-sha256", sha256(adoption).hexdigest(),
            "--evaluation-sha256", sha256(evaluation).hexdigest(),
        ], timeout=20))
        self.assertEqual((result["status"], result["remaining_rounds"]), ("satisfied", 1))
