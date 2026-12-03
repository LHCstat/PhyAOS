from copy import deepcopy
from hashlib import sha256
import json
import unittest

from phyaos.phybench import MAX_OBSERVATION_BYTES, compare_results, freeze_manifest, plan_runs, record_result

from test_phybench import fixture_manifest


class PhyBenchRecordTests(unittest.TestCase):
    def setUp(self):
        self.frozen = freeze_manifest(fixture_manifest())
        self.pin = self.frozen["manifest_sha256"]
        requests = plan_runs(self.frozen, expected_manifest_sha256=self.pin)
        self.native, self.memory = (next(run for run in requests if run["arm"] == arm and run["seed"] == 4)
                                    for arm in ("native", "with-memory"))

    @staticmethod
    def observation(run, cost=None):
        return {
            "run_sha256": run["run_sha256"], "status": "completed",
            "metrics": {"correctness": 0.5, "reliability": 0.75, "reproducibility": 1,
                        "elapsed_seconds": 2.5, "tokens": 10, "cost_usd": cost},
        }

    @staticmethod
    def encode(value):
        return json.dumps(value, ensure_ascii=False).encode("utf-8")

    def record(self, run, raw, *, pin=None):
        return record_result(self.frozen, run, raw, expected_manifest_sha256=self.pin if pin is None else pin)

    def test_records_exact_scoring_bytes_and_verified_compare_bindings(self):
        observation = self.observation(self.native)
        raw = self.encode(observation)
        native = self.record(self.native, raw)
        self.assertEqual(self.record(self.native, raw), native)
        spaced = b"\xef\xbb\xbf " + raw + b"\r\n"
        self.assertEqual(self.record(self.native, spaced),
                         {**native, "evidence_sha256": sha256(spaced).hexdigest()})
        self.assertEqual(native["evidence_sha256"], sha256(raw).hexdigest())
        self.assertEqual({field: native[field] for field in ("arm", "task", "seed")},
                         {"arm": "native", "task": "eigenvalues", "seed": 4})
        for field in ("manifest_sha256", "controls_sha256"):
            self.assertEqual(native[field], self.frozen[field])
        for field in ("input_sha256", "rubric_sha256"):
            self.assertEqual(native[field], self.frozen["task_digests"]["eigenvalues"][field])
        self.assertNotIn("run_sha256", native)
        memory = self.record(self.memory, self.encode(self.observation(self.memory, cost=0)))
        report = compare_results(self.frozen, [native, memory])
        self.assertEqual(report["arms"]["native"]["cost"],
                         {"known_total_usd": None, "measured_repeats": 0, "unknown_repeats": 1})
        self.assertEqual(report["arms"]["with-memory"]["cost"],
                         {"known_total_usd": 0, "measured_repeats": 1, "unknown_repeats": 0})

    def test_rejects_mismatched_runs_tampered_run_inputs_and_manifest_pins(self):
        raw = self.encode(self.observation(self.native))
        with self.assertRaisesRegex(ValueError, "expected pin"):
            self.record(self.native, raw, pin="1" * 64)
        with self.assertRaisesRegex(ValueError, "different run"):
            self.record(self.memory, raw)
        changed = deepcopy(self.native)
        changed["input"]["matrix"][0][0] = 100
        with self.assertRaisesRegex(ValueError, "frozen binding"):
            self.record(changed, raw)

    def test_rejects_observation_authored_identity_controls_and_evidence(self):
        observation = self.observation(self.native)
        for field in ("arm", "task", "seed", "manifest_sha256", "controls_sha256", "input_sha256", "rubric_sha256",
                      "evidence_sha256"):
            with self.subTest(field=field), self.assertRaisesRegex(ValueError, "scoring observation"):
                self.record(self.native, self.encode({**observation, field: "forged"}))
        with self.assertRaisesRegex(ValueError, "completed"):
            self.record(self.native, self.encode({**observation, "failure_reason": None}))
        with self.assertRaisesRegex(ValueError, "result metrics"):
            self.record(self.native, self.encode({**observation, "metrics": {"cost_usd": 0}}))
        observation["metrics"]["tokens"] = True
        with self.assertRaisesRegex(ValueError, "tokens"):
            self.record(self.native, self.encode(observation))

    def test_failure_reason_and_observed_resources_pass_to_comparison(self):
        raw = self.encode({"run_sha256": self.native["run_sha256"], "status": "timed_out",
                           "metrics": {"elapsed_seconds": 30}, "failure_reason": "达到测试时限"})
        row = self.record(self.native, raw)
        self.assertEqual(row["failure_reason"], "达到测试时限")
        self.assertEqual(row["metrics"], {"elapsed_seconds": 30})
        self.assertEqual(row["evidence_sha256"], sha256(raw).hexdigest())
        self.assertEqual(compare_results(self.frozen, [row])["arms"]["native"]["outcomes"]["timed_out"], 1)
        for reason in (None, ""):
            with self.subTest(reason=reason), self.assertRaisesRegex(ValueError, "failure reason"):
                self.record(self.native, self.encode({"run_sha256": self.native["run_sha256"], "status": "timed_out",
                                                     "metrics": {}, "failure_reason": reason}))
        invalid_unicode = json.dumps({"run_sha256": self.native["run_sha256"], "status": "timed_out",
                                      "metrics": {}, "failure_reason": "\ud800"}).encode("ascii")
        with self.assertRaisesRegex(ValueError, "failure reason"):
            self.record(self.native, invalid_unicode)

    def test_rejects_invalid_duplicate_inexact_and_oversized_json(self):
        raw = self.encode(self.observation(self.native))
        for invalid in (b"\xff", b"null", b"{} XXX", b"[" * 3000 + b"0" + b"]" * 3000,
                        raw.replace(b'"cost_usd": null', b'"cost_usd": 1e-400'),
                        raw.replace(b'"cost_usd": null', b'"cost_usd": 0.12500000000000001'),
                        raw.replace(b'"cost_usd": null', b'"cost_usd": 0, "cost_usd": null')):
            with self.subTest(invalid=invalid[:80]), self.assertRaises(ValueError):
                self.record(self.native, invalid)
        boundary = raw + b" " * (MAX_OBSERVATION_BYTES - len(raw))
        self.assertEqual(self.record(self.native, boundary)["evidence_sha256"], sha256(boundary).hexdigest())
        for invalid in ("not bytes", bytearray(raw), b"", boundary + b" "):
            with self.subTest(kind=type(invalid).__name__), self.assertRaisesRegex(ValueError, "bytes"):
                self.record(self.native, invalid)
