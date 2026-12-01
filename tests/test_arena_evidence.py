import json
import unittest


def hypothesis(identifier, predictions, falsifiers=()):
    return {
        "id": identifier,
        "mechanism": "proposed mechanism",
        "claim": "strongly supported",
        "predictions": {
            experiment: {"mean": mean, "sigma": sigma}
            for experiment, (mean, sigma) in predictions.items()
        },
        "falsifiers": list(falsifiers),
    }


def observation(identifier, experiment, value, sigma):
    return {
        "id": identifier,
        "experiment": experiment,
        "value": value,
        "sigma": sigma,
        "source": f"measurement:{identifier}",
    }


class ArenaEvidenceTests(unittest.TestCase):
    def assess(self, hypotheses, observations):
        from phyaos.arena_evidence import assess_evidence

        return assess_evidence({entry["id"]: entry for entry in hypotheses}, observations)

    def test_uses_combined_uncertainty_and_inclusive_thresholds(self):
        candidate = hypothesis("h", {"x": (10, 3)}, ["x"])
        observations = [
            observation("support", "x", 15, 4),
            observation("uncertain", "x", 0, 4),
            observation("against", "x", -5, 4),
        ]

        report = self.assess([candidate], observations)
        assessed = report["hypotheses"]["h"]
        evidence = {row["observation_id"]: row for row in assessed["evidence"]}
        self.assertEqual(assessed["status"], "falsified")
        self.assertEqual(report["ranking"], [])
        self.assertEqual(evidence["support"]["z"], 1)
        self.assertEqual(evidence["support"]["combined_sigma"], 5)
        self.assertEqual(evidence["support"]["assessment"], "supports")
        self.assertEqual(evidence["support"]["source"], "measurement:support")
        self.assertEqual(evidence["uncertain"]["assessment"], "inconclusive")
        self.assertEqual(evidence["against"]["z"], -3)
        self.assertEqual(evidence["against"]["assessment"], "contradicts")
        self.assertEqual(evidence["against"]["source"], "measurement:against")

    def test_preserves_contrary_evidence_outside_declared_falsifiers(self):
        candidate = hypothesis("h", {"x": (0, 0), "y": (0, 0)}, ["y"])
        report = self.assess([candidate], [observation("contrary", "x", 8, 1)])

        assessed = report["hypotheses"]["h"]
        self.assertEqual(assessed["status"], "inconclusive")
        self.assertEqual(assessed["evidence"][0]["assessment"], "contradicts")
        self.assertEqual(assessed["missing_experiment_ids"], ["y"])
        self.assertEqual(assessed["unmeasured_falsifier_ids"], ["y"])

    def test_ranks_only_common_measurements_and_penalizes_uncertainty(self):
        precise = hypothesis("precise", {"common": (0, 0), "local": (0, 0)})
        broad = hypothesis("broad", {"common": (0, 4)})
        report = self.assess(
            [broad, precise],
            [observation("partial", "local", 100, 1), observation("shared", "common", 0, 3)],
        )

        self.assertEqual(report["common_observation_ids"], ["shared"])
        self.assertEqual(report["ranking"], ["precise", "broad"])
        self.assertEqual(report["hypotheses"]["precise"]["common_score"], 0)
        self.assertAlmostEqual(report["hypotheses"]["broad"]["common_score"], -0.5108256237659907)
        self.assertEqual(report["hypotheses"]["broad"]["unpredicted_observation_ids"], ["partial"])

    def test_excludes_a_falsified_candidate_even_with_the_best_common_score(self):
        falsified = hypothesis("falsified", {"common": (0, 0), "local": (0, 0)}, ["local"])
        surviving = hypothesis("surviving", {"common": (1, 0)})
        report = self.assess(
            [falsified, surviving],
            [observation("shared", "common", 0, 1), observation("falsifier", "local", 3, 1)],
        )

        self.assertEqual(report["ranking"], ["surviving"])
        self.assertGreater(
            report["hypotheses"]["falsified"]["common_score"],
            report["hypotheses"]["surviving"]["common_score"],
        )

    def test_narrow_falsified_prediction_does_not_erase_survivors_shared_evidence(self):
        left = hypothesis("left", {"shared": (2, 0)})
        right = hypothesis("right", {"shared": (3, 0)})
        rejected = hypothesis("rejected", {"control": (0, 0)}, ["control"])
        report = self.assess(
            [left, right, rejected],
            [observation("x", "shared", 2, 1), observation("y", "control", 9, 1)],
        )
        self.assertEqual(report["common_observation_ids"], ["x"])
        self.assertEqual(report["ranking"], ["left", "right"])
        verdict = report["hypotheses"]["rejected"]
        self.assertEqual(verdict["status"], "falsified")
        self.assertIsNone(verdict["common_score"])
        self.assertEqual(verdict["evidence"][0]["observation_id"], "y")

    def test_measurement_in_multimodal_gap_does_not_support_predictive_mixture(self):
        from phyaos.arena_candidates import prepare_hypotheses
        from phyaos.arena_evidence import assess_evidence

        parents = {
            identifier: hypothesis(identifier, {"x": (mean, 0.1)}, ["x"])
            for identifier, mean in [("left", -10), ("right", 10), ("center", 0)]
        }
        mixture = {"id": "mix", "mechanism": "mixture", "claim": "Two branches.",
                   "parents": {"left": 0.5, "right": 0.5}, "falsifiers": ["x"]}
        result = prepare_hypotheses(parents, [mixture])
        evidence = assess_evidence(result["hypotheses"], [observation("middle", "x", 0, 0.1)])
        assessed = evidence["hypotheses"]["mix"]
        self.assertEqual(assessed["status"], "falsified")
        self.assertAlmostEqual(assessed["common_score"], -2500.34657359028)
        self.assertEqual(evidence["ranking"], ["center"])

    def test_reports_local_evidence_without_an_incomparable_ranking(self):
        left = hypothesis("left", {"x": (1, 0)})
        right = hypothesis("right", {"y": (1, 0)})
        report = self.assess([left, right], [observation("partial", "x", 1, 1)])

        self.assertEqual(report["common_observation_ids"], [])
        self.assertEqual(report["ranking"], [])
        self.assertEqual(report["hypotheses"]["left"]["status"], "supported")
        self.assertEqual(report["hypotheses"]["right"]["status"], "unmeasured")
        self.assertIsNone(report["hypotheses"]["left"]["common_score"])
        self.assertIsNone(report["hypotheses"]["right"]["common_score"])

    def test_prose_alone_produces_no_evidence_or_ranking(self):
        report = self.assess([hypothesis("h", {"x": (1, 0)}, ["x"])], [])

        self.assertEqual(report["ranking"], [])
        self.assertEqual(report["hypotheses"]["h"]["status"], "unmeasured")
        self.assertEqual(report["hypotheses"]["h"]["evidence"], [])

    def test_uses_stable_ids_for_ties_and_observation_order(self):
        candidates = [hypothesis("b", {"x": (0, 0)}), hypothesis("a", {"x": (0, 0)})]
        measurements = [observation("second", "x", 1, 1), observation("first", "x", -1, 1)]

        report = self.assess(candidates, measurements)
        self.assertEqual(report["ranking"], ["a", "b"])
        self.assertEqual(report["common_observation_ids"], ["first", "second"])
        self.assertEqual(report, self.assess(list(reversed(candidates)), list(reversed(measurements))))

    def test_stays_finite_when_raw_residual_overflows_but_z_is_representable(self):
        candidate = hypothesis("h", {"x": (-1.5e308, 0)})
        report = self.assess([candidate], [observation("wide", "x", 1.5e308, 1.5e308)])

        self.assertEqual(report["hypotheses"]["h"]["evidence"][0]["z"], 2)
        json.dumps(report, allow_nan=False)

    def test_rejects_combined_sigma_or_score_outside_float_range(self):
        for model_sigma, observed_sigma in [(1.5e308, 1.5e308), (0, 1)]:
            with self.subTest(model_sigma=model_sigma, observed_sigma=observed_sigma):
                candidate = hypothesis("h", {"x": (0, model_sigma)})
                with self.assertRaises(ValueError):
                    self.assess([candidate], [observation("large", "x", 1e200, observed_sigma)])
