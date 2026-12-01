import math
import unittest


def hypothesis(candidate_id, claim, *, mechanism="spin-orbit", predictions=None, falsifiers=None):
    return {
        "id": candidate_id,
        "mechanism": mechanism,
        "claim": claim,
        "predictions": {"sweep": {"mean": 2.0, "sigma": 0.5}} if predictions is None else predictions,
        "falsifiers": ["sweep"] if falsifiers is None else falsifiers,
    }


def mixture(parents, *, candidate_id="mix", falsifiers=None):
    return {
        "id": candidate_id,
        "mechanism": "hybrid",
        "claim": "The two contributions coexist.",
        "parents": parents,
        "falsifiers": ["sweep"] if falsifiers is None else falsifiers,
    }


class ArenaCandidateTests(unittest.TestCase):
    def test_lexical_and_numerical_aliases_resolve_to_a_stable_representative(self):
        from phyaos.arena_candidates import prepare_hypotheses

        title = "Spin orbit coupling drives a measurable field dependent transition"
        candidates = {
            "z-copy": hypothesis(
                "z-copy", "ＳＰＩＮ orbit coupling drives the measurable field-dependent transition!",
                mechanism="ＳＰＩＮ＿ＯＲＢＩＴ", predictions={"sweep": {"mean": 2.0 + 1e-12, "sigma": 0.5}},
            ),
            "a-original": hypothesis("a-original", title),
            "m-copy": hypothesis("m-copy", f"{title} here"),
        }

        result = prepare_hypotheses(candidates, [])
        self.assertEqual(list(result["hypotheses"]), ["a-original"])
        self.assertEqual([(row["id"], row["representative_id"]) for row in result["duplicates"]],
                         [("m-copy", "a-original"), ("z-copy", "a-original")])
        self.assertEqual(result, prepare_hypotheses(dict(reversed(list(candidates.items()))), []))

    def test_lexical_resemblance_does_not_override_scientific_distinctions(self):
        from phyaos.arena_candidates import prepare_hypotheses

        title = "Spin orbit coupling drives a measurable field dependent transition"
        candidates = {
            "anchor": hypothesis("anchor", title),
            "different-mechanism": hypothesis("different-mechanism", title, mechanism="phonon"),
            "different-mean": hypothesis("different-mean", title, predictions={"sweep": {"mean": 2.01, "sigma": 0.5}}),
            "different-sigma": hypothesis("different-sigma", title, predictions={"sweep": {"mean": 2.0, "sigma": 0.51}}),
            "different-falsifier": hypothesis("different-falsifier", title, falsifiers=[]),
            "different-coverage": hypothesis("different-coverage", title, predictions={
                "sweep": {"mean": 2.0, "sigma": 0.5}, "extra": {"mean": 1.0, "sigma": 0.7},
            }),
            "different-claim": hypothesis("different-claim", "The field stabilizes paired electrons."),
            "negative-claim": hypothesis("negative-claim", title.replace("drives", "never drives")),
        }

        result = prepare_hypotheses(candidates, [])
        self.assertEqual(set(result["hypotheses"]), set(candidates))
        self.assertEqual(result["duplicates"], [])

    def test_unsegmented_chinese_claims_have_lexical_similarity(self):
        from phyaos.arena_candidates import prepare_hypotheses

        original = "自旋轨道耦合使薄膜在低温外加磁场下形成可测量各向异性能隙"
        candidates = {
            "a": hypothesis("a", original, mechanism="自旋轨道耦合"),
            "b": hypothesis("b", original.replace("形成", "呈现"), mechanism="自旋轨道耦合"),
            "c": hypothesis("c", original.replace("形成", "不形成"), mechanism="自旋轨道耦合"),
        }

        result = prepare_hypotheses(candidates, [])
        self.assertEqual(list(result["hypotheses"]), ["a", "c"])
        self.assertEqual(result["duplicates"][0]["id"], "b")

    def test_preserves_mathematical_operators_in_claims_and_mechanisms(self):
        from phyaos.arena_candidates import prepare_hypotheses

        candidates = {
            "a": hypothesis("a", "The shift is x + y.", mechanism="exchange A+B"),
            "b": hypothesis("b", "The shift is x - y.", mechanism="exchange A+B"),
            "c": hypothesis("c", "The shift is x + y.", mechanism="exchange A−B"),
        }

        self.assertEqual(list(prepare_hypotheses(candidates, [])["hypotheses"]), ["a", "b", "c"])

    def test_preserves_opposing_directional_claims_with_the_same_predictions(self):
        from phyaos.arena_candidates import prepare_hypotheses

        template = "The observed energy preference is governed by {} elastic coupling between equivalent layers."
        candidates = {name: hypothesis(name, template.format(direction))
                      for name, direction in [("a", "stronger"), ("b", "weaker")]}
        self.assertEqual(prepare_hypotheses(candidates, [])["duplicates"], [])

    def test_near_equal_large_means_are_distinct_at_small_uncertainty(self):
        from phyaos.arena_candidates import prepare_hypotheses

        candidates = {
            candidate_id: hypothesis(candidate_id, "A shared claim", predictions={
                "sweep": {"mean": mean, "sigma": 1e-6},
            })
            for candidate_id, mean in [("a", 1e10), ("b", 1e10 + 1e-3)]
        }

        self.assertEqual(list(prepare_hypotheses(candidates, [])["hypotheses"]), ["a", "b"])

    def test_explicit_mixture_keeps_intersection_and_between_parent_variance(self):
        from phyaos.arena_candidates import prepare_hypotheses

        left = {"sweep": {"mean": 2.0, "sigma": 1.0}, "left-only": {"mean": 0.0, "sigma": 1.0}}
        right = {"sweep": {"mean": 6.0, "sigma": 2.0}, "right-only": {"mean": 0.0, "sigma": 1.0}}
        candidates = {
            "a": hypothesis("a", "The field aligns spins.", predictions=left),
            "a-alias": hypothesis("a-alias", "The field aligns spins!", predictions=left),
            "b": hypothesis("b", "The field decouples spins.", mechanism="phonon", predictions=right),
        }

        result = prepare_hypotheses(candidates, [mixture({"a-alias": 0.25, "b": 0.75})])
        combined = result["hypotheses"]["mix"]
        self.assertEqual(list(combined["predictions"]), ["sweep"])
        self.assertAlmostEqual(combined["predictions"]["sweep"]["mean"], 5.0)
        self.assertAlmostEqual(combined["predictions"]["sweep"]["sigma"], 2.5)
        self.assertEqual(result["lineage"], [{
            "id": "mix", "parents": {"a-alias": 0.25, "b": 0.75},
            "canonical_parents": {"a": 0.25, "b": 0.75}, "prediction_ids": ["sweep"],
            "method": "convex_mixture_moment_match",
        }])

    def test_mixture_moment_matching_preserves_representable_extremes(self):
        from phyaos.arena_candidates import prepare_hypotheses

        candidates = {
            candidate_id: hypothesis(candidate_id, "A claim", mechanism=candidate_id, predictions={
                "sweep": {"mean": mean, "sigma": 1e200},
            })
            for candidate_id, mean in [("a", -1e308), ("b", 1e308)]
        }

        result = prepare_hypotheses(candidates, [mixture({"a": 0.25, "b": 0.75})])
        prediction = result["hypotheses"]["mix"]["predictions"]["sweep"]
        self.assertTrue(math.isclose(prediction["mean"], 5e307))
        self.assertTrue(math.isclose(prediction["sigma"], 8.660254037844386e307))

    def test_tiny_weighted_large_parent_does_not_erase_the_other_mean(self):
        from phyaos.arena_candidates import prepare_hypotheses

        candidates = {
            name: hypothesis(name, "A claim", mechanism=name, predictions={"sweep": {"mean": mean, "sigma": 0}})
            for name, mean in [("a", 1e308), ("b", 1.0)]
        }
        result = prepare_hypotheses(candidates, [mixture({"a": 1e-308, "b": 1.0})])
        prediction = result["hypotheses"]["mix"]["predictions"]["sweep"]
        self.assertAlmostEqual(prediction["mean"], 2.0)
        self.assertTrue(math.isclose(prediction["sigma"], 1e154))

    def test_rejects_invalid_mixture_definitions(self):
        from phyaos.arena_candidates import prepare_hypotheses

        candidates = {
            "a": hypothesis("a", "The field aligns spins.", predictions={
                "sweep": {"mean": 2.0, "sigma": 1.0}, "left-only": {"mean": 0.0, "sigma": 1.0},
            }),
            "b": hypothesis("b", "The spacing tracks ion size.", mechanism="packing"),
            "c": hypothesis("c", "The thin film responds differently.", mechanism="phonon", predictions={
                "other": {"mean": 0.0, "sigma": 1.0},
            }, falsifiers=["other"]),
        }
        candidates["a-alias"] = {**candidates["a"], "id": "a-alias"}
        cases = [
            ([mixture({"a": 0.5, "b": 0.4})], "sum to 1"),
            ([mixture({"a": 1.0, "b": 0.0})], "positive"),
            ([mixture({"a": 0.5, "b": float("nan")})], "positive"),
            ([mixture({"a": True, "b": 0.5})], "positive"),
            ([mixture({"a": 1.0})], "at least two"),
            ([mixture({"a": 0.5, "a-alias": 0.5})], "same canonical parent"),
            ([mixture({"a": 0.5, "missing": 0.5})], "unknown parent"),
            ([mixture({"mix": 0.5, "a": 0.5})], "nested combinations"),
            ([mixture({"later": 0.5, "a": 0.5}), mixture({"mix": 0.5, "a": 0.5}, candidate_id="later")],
             "nested combinations"),
            ([mixture({"a": 0.5, "b": 0.5}, candidate_id="a-alias")], "duplicate candidate"),
            ([mixture({"a": 0.5, "c": 0.5})], "no common predictions"),
            ([mixture({"a": 0.5, "b": 0.5}, falsifiers=["left-only"])], "outside common predictions"),
        ]

        for combinations, error in cases:
            with self.subTest(combinations=combinations), self.assertRaisesRegex(ValueError, error):
                prepare_hypotheses(candidates, combinations)
