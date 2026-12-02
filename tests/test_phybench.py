from copy import deepcopy
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest

from phyaos.phybench import compare_results, freeze_manifest


def fixture_manifest():
    return {
        "schema_version": 1,
        "evidence_kind": "fixture",
        "baseline": "native",
        "controls": {
            "model": "fixture-model",
            "model_version": "2026-12-02",
            "permissions": ["read-workspace", "write-output"],
            "budget": {"seconds": 30, "tokens": 800, "cost_usd": 0.5},
        },
        "arms": [
            {"id": "native", "features": []},
            {"id": "with-memory", "features": ["memory"]},
        ],
        "tasks": [{
            "id": "eigenvalues", "category": "quantum-mechanics", "seeds": [11, 4],
            "input": {"matrix": [[2, 1], [1, 2]]},
            "rubric": {"evaluator": "fixture", "absolute_tolerance": 0.0001},
        }],
    }


def fixture_result(frozen, arm, seed, *, status="completed", correctness=1.0, cost=None, seconds=2):
    task = frozen["task_digests"]["eigenvalues"]
    return {
        "arm": arm,
        "task": "eigenvalues",
        "seed": seed,
        "status": status,
        "failure_reason": None if status == "completed" else "fixture failure",
        "manifest_sha256": frozen["manifest_sha256"],
        "controls_sha256": frozen["controls_sha256"],
        "input_sha256": task["input_sha256"],
        "rubric_sha256": task["rubric_sha256"],
        "evidence_sha256": "a" * 64,
        "metrics": {
            "correctness": correctness if status == "completed" else None,
            "reliability": 0.9 if status == "completed" else None,
            "reproducibility": 0.8 if status == "completed" else None,
            "elapsed_seconds": seconds, "tokens": 120, "cost_usd": cost, "human_interventions": 0,
        },
    }


class PhyBenchTests(unittest.TestCase):
    def setUp(self):
        self.frozen = freeze_manifest(fixture_manifest())

    def test_cli_freezes_and_compares_against_the_saved_artifact(self):
        with TemporaryDirectory() as temporary:
            root = Path(temporary)
            manifest, frozen_file, results = (root / name for name in ("manifest.json", "frozen.json", "results.json"))
            manifest.write_text(json.dumps(fixture_manifest()), encoding="utf-8-sig")
            command = [sys.executable, "-m", "phyaos", "bench"]
            output = subprocess.check_output([*command, "freeze", str(manifest)], timeout=30)
            frozen_file.write_bytes(output)
            frozen = json.loads(output)
            self.assertEqual(frozen, self.frozen)
            rows = [fixture_result(frozen, "native", 4, cost=0),
                    fixture_result(frozen, "with-memory", 4, correctness=0.5, cost=0)]
            results.write_text(json.dumps(rows), encoding="utf-8")
            output = subprocess.check_output([*command, "compare", str(frozen_file), str(results)], timeout=30)
            report = json.loads(output)
        self.assertEqual(report, compare_results(self.frozen, rows))
        self.assertEqual(report["comparisons"]["with-memory"]["paired_deltas"]["correctness"]["mean"], -0.5)

    def test_freeze_is_order_independent_for_sets_and_binds_inputs_and_rubric(self):
        reordered = fixture_manifest()
        reordered["arms"].reverse()
        reordered["controls"]["permissions"].reverse()
        reordered["tasks"][0]["seeds"].reverse()
        self.assertEqual(freeze_manifest(reordered), self.frozen)

        reordered["tasks"][0]["rubric"]["absolute_tolerance"] = 0.1
        changed = freeze_manifest(reordered)
        self.assertNotEqual(changed["manifest_sha256"], self.frozen["manifest_sha256"])
        self.assertNotEqual(changed["task_digests"]["eigenvalues"]["rubric_sha256"],
                            self.frozen["task_digests"]["eigenvalues"]["rubric_sha256"])
        self.assertEqual(changed["controls_sha256"], self.frozen["controls_sha256"])

    def test_rejects_invalid_controls_and_duplicate_pairs(self):
        for alteration in (
            {"seconds": float("nan"), "tokens": 10, "cost_usd": 1},
            {"seconds": 60, "tokens": True, "cost_usd": 1},
        ):
            data = fixture_manifest()
            data["controls"]["budget"] = alteration
            with self.assertRaises(ValueError):
                freeze_manifest(data)

        data = fixture_manifest()
        data["tasks"][0]["seeds"].append(4)
        with self.assertRaisesRegex(ValueError, "Duplicate"):
            freeze_manifest(data)

    def test_rejects_tampered_freeze_unplanned_results_and_mismatched_controls(self):
        row = fixture_result(self.frozen, "native", 4)
        with self.assertRaisesRegex(ValueError, "controls_sha256"):
            compare_results(self.frozen, [{**row, "controls_sha256": "b" * 64}])
        with self.assertRaisesRegex(ValueError, "rubric_sha256"):
            compare_results(self.frozen, [{**row, "rubric_sha256": "b" * 64}])
        with self.assertRaisesRegex(ValueError, "Unplanned"):
            compare_results(self.frozen, [{**row, "seed": 9}])
        with self.assertRaisesRegex(ValueError, "Duplicate"):
            compare_results(self.frozen, [row, row])
        tampered = deepcopy(self.frozen)
        tampered["manifest"]["tasks"][0]["input"]["matrix"][0][0] = 999
        with self.assertRaisesRegex(ValueError, "Frozen manifest"):
            compare_results(tampered, [])

    def test_reports_failures_missing_repeats_and_observed_only_cost(self):
        report = compare_results(self.frozen, [
            fixture_result(self.frozen, "native", 4, cost=0.12),
            fixture_result(self.frozen, "native", 11),
            fixture_result(self.frozen, "with-memory", 4, status="failed"),
        ])
        candidate = report["arms"]["with-memory"]
        self.assertEqual(report["evidence_kind"], "fixture")
        self.assertEqual(candidate["planned_repeats"], 2)
        self.assertEqual(candidate["observed_repeats"], 1)
        self.assertEqual(candidate["outcomes"], {"failed": 1, "missing": 1})
        self.assertEqual(candidate["raw_completion_rate"], 0)
        self.assertIsNone(candidate["budget_verified_completion_rate"])
        self.assertEqual(candidate["cost"], {"measured_repeats": 0, "unknown_repeats": 1, "known_total_usd": None})
        self.assertEqual(report["arms"]["native"]["cost"], {
            "measured_repeats": 1, "unknown_repeats": 1, "known_total_usd": 0.12,
        })
        comparison = report["comparisons"]["with-memory"]
        self.assertEqual(comparison["features_added"], ["memory"])
        self.assertEqual(comparison["paired_deltas"]["correctness"]["count"], 0)
        self.assertEqual(comparison["pairs"][0]["candidate"]["failure_reason"], "fixture failure")
        self.assertEqual(comparison["pairs"][0]["raw_completion_delta"], -1)
        self.assertEqual(comparison["raw_paired_completion_delta"]["count"], 1)
        self.assertEqual(comparison["pairs_with_raw_completion_regressions"], 1)
        self.assertEqual(comparison["paired_deltas"]["qualified_completion"]["count"], 0)
        self.assertEqual(comparison["pairs"][1]["candidate"]["status"], "missing")

    def test_paired_descriptive_deltas_include_harmful_results_and_known_zero_cost(self):
        rows = [
            fixture_result(self.frozen, "native", 4, correctness=1, cost=0, seconds=1),
            fixture_result(self.frozen, "native", 11, correctness=0, cost=0.1, seconds=4),
            fixture_result(self.frozen, "with-memory", 4, correctness=0.5, cost=0.05, seconds=2),
            fixture_result(self.frozen, "with-memory", 11, correctness=0.5, cost=0.1, seconds=2),
        ]
        report = compare_results(self.frozen, list(reversed(rows)))
        self.assertEqual(report, compare_results(self.frozen, rows))
        comparison = report["comparisons"]["with-memory"]
        deltas = comparison["paired_deltas"]["correctness"]
        self.assertEqual((deltas["count"], deltas["mean"], deltas["min"], deltas["max"]), (2, 0, -0.5, 0.5))
        self.assertAlmostEqual(deltas["sample_stddev"], 2 ** -0.5)
        self.assertEqual(comparison["paired_deltas"]["cost_usd"]["count"], 2)
        self.assertEqual(comparison["pairs"][0]["regressions"], ["correctness", "elapsed_seconds", "cost_usd"])

    def test_discloses_but_does_not_score_an_over_budget_completion(self):
        report = compare_results(self.frozen, [
            fixture_result(self.frozen, "native", 4, cost=0),
            fixture_result(self.frozen, "with-memory", 4, cost=0.6, seconds=31),
        ])
        comparison = report["comparisons"]["with-memory"]
        pair = comparison["pairs"][0]
        self.assertEqual(pair["candidate"]["status"], "completed")
        self.assertEqual(pair["candidate"]["budget_violations"], ["elapsed_seconds", "cost_usd"])
        self.assertEqual(pair["regressions"], ["qualified_completion", "elapsed_seconds", "cost_usd"])
        self.assertEqual(comparison["paired_deltas"]["correctness"]["count"], 0)
        self.assertEqual(report["arms"]["with-memory"]["cost"]["known_total_usd"], 0.6)
        self.assertEqual(report["arms"]["with-memory"]["raw_completion_rate"], 0.5)
        self.assertEqual(report["arms"]["with-memory"]["budget_verified_completion_rate"], 0)

    def test_unknown_budget_measurements_remain_visible_with_a_score(self):
        unmeasured = fixture_result(self.frozen, "native", 4, seconds=None)
        unmeasured["metrics"]["tokens"] = None
        report = compare_results(self.frozen, [
            unmeasured,
            fixture_result(self.frozen, "with-memory", 4, correctness=0.5, cost=0),
        ])
        arm = report["arms"]["native"]
        comparison = report["comparisons"]["with-memory"]
        pair = comparison["pairs"][0]
        self.assertEqual(arm["raw_completion_rate"], 0.5)
        self.assertEqual(arm["raw_observed_completion_rate"], 1)
        self.assertEqual(arm["budget_unverified_repeats"], 1)
        self.assertEqual(arm["budget_unverified_completions"], 1)
        self.assertEqual(arm["qualified_completions"], 0)
        self.assertIsNone(arm["budget_verified_completion_rate"])
        self.assertEqual(arm["metrics"]["correctness"]["count"], 0)
        self.assertEqual(arm["budget_unverified_quality"]["correctness"]["mean"], 1.0)
        self.assertEqual(pair["baseline"]["budget_unmeasured"], ["elapsed_seconds", "tokens", "cost_usd"])
        self.assertEqual(pair["baseline"]["metrics"]["correctness"], 1.0)
        self.assertEqual(comparison["paired_deltas"]["qualified_completion"]["count"], 0)
        self.assertEqual(comparison["paired_deltas"]["correctness"]["count"], 0)
        self.assertEqual(comparison["paired_deltas"]["cost_usd"]["count"], 0)
        self.assertEqual(pair["raw_completion_delta"], 0)
