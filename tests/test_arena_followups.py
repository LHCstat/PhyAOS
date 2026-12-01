import json
import math
import unittest


def experiment(experiment_id, *, expected_sigma=1.0, cost=1.0):
    return {
        "id": experiment_id,
        "observable": "Excitation energy",
        "unit": "meV",
        "expected_sigma": expected_sigma,
        "cost": cost,
        "method": "Spectroscopy",
    }


def hypothesis(hypothesis_id, **predictions):
    return {
        "id": hypothesis_id,
        "mechanism": "Model mechanism",
        "claim": "Model claim",
        "predictions": {
            experiment_id: {"mean": mean, "sigma": sigma}
            for experiment_id, (mean, sigma) in predictions.items()
        },
        "falsifiers": [],
    }


def observation(observation_id, experiment_id, value, sigma=0.5):
    return {
        "id": observation_id,
        "experiment": experiment_id,
        "value": value,
        "sigma": sigma,
        "source": f"instrument record {observation_id}",
    }


class ExperimentRecommendationsTests(unittest.TestCase):
    def test_measurement_uncertainty_model_uncertainty_cost_and_pair_coverage_affect_rank(self):
        from phyaos.arena_followups import recommend_experiments

        experiments = {
            "full": experiment("full", expected_sigma=2.0),
            "partial": experiment("partial", expected_sigma=2.0),
            "expensive": experiment("expensive", expected_sigma=2.0, cost=2.0),
            "noisy": experiment("noisy", expected_sigma=4.0),
            "uncertain": experiment("uncertain", expected_sigma=2.0),
        }
        hypotheses = {
            "c": hypothesis("c", full=(4, 2), expensive=(4, 2), noisy=(4, 2), uncertain=(4, 4)),
            "a": hypothesis("a", full=(0, 2), partial=(0, 2), expensive=(0, 2), noisy=(0, 2), uncertain=(0, 4)),
            "b": hypothesis("b", full=(2, 2), partial=(4, 2), expensive=(2, 2), noisy=(2, 2), uncertain=(2, 4)),
        }

        recommendations = recommend_experiments(experiments, hypotheses, [])

        self.assertEqual([row["experiment"] for row in recommendations],
                         ["full", "noisy", "uncertain", "expensive", "partial"])
        full, _, _, expensive, partial = recommendations
        self.assertAlmostEqual(full["expected_separation_sigma"], 0.769800358919501)
        self.assertAlmostEqual(expensive["score"], 0.3849001794597505)
        self.assertAlmostEqual(partial["expected_separation_sigma"], 1.1547005383792517)
        self.assertAlmostEqual(partial["score"], 0.3849001794597505)
        self.assertAlmostEqual(partial["pair_coverage"], 1 / 3)
        self.assertEqual((partial["covered_pairs"], partial["total_pairs"]), (1, 3))

    def test_excludes_measured_experiments_and_prior_falsifications(self):
        from phyaos.arena_followups import recommend_experiments

        experiments = {name: experiment(name) for name in ("z", "already-measured", "a", "single", "coincident")}
        hypotheses = {
            "excluded": hypothesis("excluded", z=(100, 1), a=(100, 1), single=(100, 1)),
            "first": hypothesis(
                "first", z=(0, 1), a=(0, 1), single=(0, 1), coincident=(1, 1), **{"already-measured": (0, 1)},
            ),
            "second": hypothesis(
                "second", z=(2, 1), a=(2, 1), coincident=(1, 1), **{"already-measured": (2, 1)},
            ),
        }
        observed = [observation("record", "already-measured", 500)]

        recommendations = recommend_experiments(experiments, hypotheses, observed, excluded_ids={"excluded"})

        self.assertEqual([row["experiment"] for row in recommendations], ["a", "z"])
        self.assertEqual(recommendations[0]["pair_separations"][0]["hypotheses"], ["first", "second"])
        self.assertEqual(
            recommend_experiments(experiments, hypotheses, observed, excluded_ids={"excluded", "first"}), []
        )

    def test_extreme_supported_values_keep_scores_finite(self):
        from phyaos.arena_followups import compare_predictions, recommend_experiments

        experiments = {
            "wide": experiment("wide", expected_sigma=1e308, cost=5e-324),
            "rescaled": experiment("rescaled", expected_sigma=5e-324, cost=1e308),
            "tiny": experiment("tiny", expected_sigma=5e-324),
        }
        hypotheses = {
            "first": hypothesis("first", wide=(1e308, 1e308), rescaled=(1, 5e-324), tiny=(5e-324, 5e-324)),
            "second": hypothesis("second", wide=(-1e308, 1e308), rescaled=(0, 5e-324), tiny=(0, 5e-324)),
        }
        recommendations = recommend_experiments(experiments, hypotheses, [])
        self.assertEqual([row["experiment"] for row in recommendations], ["wide", "rescaled", "tiny"])
        self.assertAlmostEqual(recommendations[0]["expected_separation_sigma"], 1.1547005383792515)
        self.assertAlmostEqual(recommendations[1]["score"] / 1e15, 1.168569954315626)
        self.assertAlmostEqual(recommendations[2]["score"], 1 / math.sqrt(3))
        comparisons = compare_predictions(experiments, hypotheses, [observation("end", "wide", -1e308)])
        json.dumps((recommendations, comparisons), allow_nan=False)


class PredictionComparisonsTests(unittest.TestCase):
    def test_distinct_and_coincident_forecasts_and_observation_provenance_are_reported(self):
        from phyaos.arena_followups import compare_predictions

        experiments = {name: experiment(name) for name in ("measured", "overlap", "unique")}
        hypotheses = {
            "z": hypothesis("z", measured=(8, 1), overlap=(0.25, 1), unique=(2, 1)),
            "a": hypothesis("a", measured=(0, 1), overlap=(0, 1)),
            "missing": hypothesis("missing"),
        }
        observed = [observation("z-run", "measured", 1), observation("a-run", "measured", 8)]

        comparisons = compare_predictions(experiments, hypotheses, observed)

        self.assertEqual([row["hypotheses"] for row in comparisons], [["a", "missing"], ["a", "z"], ["missing", "z"]])
        self.assertEqual(comparisons[0]["state"], "no_common_predictions")
        self.assertEqual(comparisons[0]["comparisons"], [])
        self.assertEqual(comparisons[1]["state"], "mixed")
        measured, overlap = comparisons[1]["comparisons"]
        self.assertEqual((measured["experiment"], measured["unit"], measured["state"], measured["measurement_state"]),
                         ("measured", "meV", "distinct", "measured"))
        self.assertAlmostEqual(measured["separation_sigma"], 5.656854249492381)
        self.assertEqual(measured["predictions"]["z"], {"mean": 8, "sigma": 1})
        self.assertEqual(
            [(row["id"], row["value"], row["sigma"], row["source"]) for row in measured["observations"]],
            [("a-run", 8, 0.5, "instrument record a-run"), ("z-run", 1, 0.5, "instrument record z-run")],
        )
        self.assertEqual(measured["observations"][0]["prediction_residuals_sigma"]["z"], 0)
        self.assertLess(measured["observations"][1]["prediction_residuals_sigma"]["z"], 0)
        self.assertEqual((overlap["state"], overlap["measurement_state"], overlap["observations"]),
                         ("coincident", "unmeasured", []))
        self.assertEqual(compare_predictions(experiments, hypotheses, [])[1]["state"], "mixed")
