import json
import sys
from types import ModuleType
import unittest
from unittest.mock import patch

import numpy as np
import sympy

from phyaos.physics_models import fit_models, predict_model


class PhysicsModelsTests(unittest.TestCase):
    def test_recovers_inverse_square_law_in_left_out_supercells(self):
        distance = np.array([1.2, 2.1, 3.6, 1.4, 2.4, 4.1, 1.7, 2.8, 4.7])
        irrelevant = [2, 1, -2, 0, 1, 2, -3, 0, 2]
        groups = np.repeat(["small", "medium", "large"], 3)
        X = np.column_stack([distance, irrelevant])
        energy = 0.75 + 3.2 / distance**2

        models = fit_models(X, energy, groups, ["D_near", "other"], ["angstrom", "1"])
        self.assertEqual(models, fit_models(X, energy, groups, ["D_near", "other"], ["angstrom", "1"]))
        self.assertEqual(models[0]["backend"], "sparse")
        self.assertLess(models[0]["cv_rmse_ev"], 1e-10)
        self.assertTrue(any(model["backend"] == "intercept" for model in models))
        self.assertEqual([m["cv_rmse_ev"] for m in models], sorted(m["cv_rmse_ev"] for m in models))
        reloaded = json.loads(json.dumps(models[0], allow_nan=False))
        self.assertEqual(reloaded["target_unit"], "eV")
        self.assertEqual(reloaded["feature_units"]["D_near"], "angstrom")
        self.assertEqual(reloaded["feature_reference_values"]["D_near"], 1.0)
        np.testing.assert_allclose(predict_model(reloaded, [[99.0, 2.0]], ["other", "D_near"]), [1.55])

    def test_intercept_cv_excludes_whole_groups_and_pools_row_residuals(self):
        models = fit_models([[1], [1], [1], [1], [1]], [1, 1, 1, 5, 9],
                            ["a", "a", "a", "b", "c"], ["site"], {"site": "1"})

        self.assertEqual(len(models), 1)
        baseline = models[0]
        self.assertEqual(baseline["backend"], "intercept")
        self.assertAlmostEqual(baseline["cv_rmse_ev"], (161.0 / 5) ** 0.5)
        np.testing.assert_allclose(predict_model(baseline, [[10], [20]], ["site"]), [3.4, 3.4])

    def test_sparse_cv_repeats_term_selection_inside_each_fit_fold(self):
        groups = np.repeat(["a", "b", "c"], 4)
        energy = np.tile([1.0, 2.0, 3.0, 4.0], 3)
        X = np.tile(energy[:, None], (1, 3))
        X[:4, 0] += 10
        X[4:8, 1] += 20
        X[8:, 2] += 30

        models = fit_models(X, energy, groups, ["m1", "m2", "m3"], ["1"] * 3, max_terms=1)
        sparse = next(model for model in models if model["backend"] == "sparse")

        self.assertAlmostEqual(sparse["cv_rmse_ev"], (1400.0 / 3) ** 0.5)
        self.assertEqual(models[0]["backend"], "intercept")

    def test_canonical_formula_expands_fit_scaling_with_mixed_feature_magnitudes(self):
        rng = np.random.default_rng(6)
        X = rng.uniform(0.8, 2.0, size=(120, 2)) * [1e-10, 1e9]
        energy = 0.4 + 2.1e10 * X[:, 0] - 3.5e-9 * X[:, 1]
        groups = np.repeat(range(4), 30)

        best = fit_models(X, energy, groups, ["small feature", "N"], ["unit_a", "unit_b"])[0]

        self.assertLess(best["cv_rmse_ev"], 1e-9)
        np.testing.assert_allclose(predict_model(best, [[1.5e-10, 1.8e9]], ["small feature", "N"]), [-2.75])

    def test_rejects_rank_deficient_transforms_and_handles_zero_domain(self):
        X = [[-1, -1, 5], [0, 0, 5], [1, 1, 5]] * 3
        energy = [3.0, 2.0, 5.0] * 3
        groups = np.repeat(["a", "b", "c"], 3)

        models = fit_models(X, energy, groups, ["x", "clone", "flat"], ["1"] * 3)

        self.assertEqual(sum(model["backend"] == "sparse" for model in models), 2)
        self.assertLess(models[0]["cv_rmse_ev"], 1e-10)
        np.testing.assert_allclose(predict_model(models[0], X, ["x", "clone", "flat"]), energy)

    def test_invalid_model_expressions_raise_value_error(self):
        cases = (
            (["feature", "missing"], "unknown feature"),
            (["number", float("nan")], "finite number"),
            (["number", True], "finite number"),
            (["pow", ["feature", "length"], 9], "integer exponent"),
            (["pow", ["feature", "length"], True], "integer exponent"),
            (["pow", ["feature", "length"], -1], "non-finite"),
            (["pow", ["pow", ["feature", "length"], -1], -1], "non-finite"),
            (["+", ["number", 0]], "invalid expression"),
            (["import", "os"], "invalid expression"),
            ("__import__('os')", "invalid expression"),
        )
        for expression, message in cases:
            with self.subTest(expression=expression):
                with self.assertRaisesRegex(ValueError, message):
                    predict_model({"expression": expression}, [[0.0]], ["length"])

    def test_rejects_single_group_and_duplicate_feature_names(self):
        with self.assertRaisesRegex(ValueError, "at least two"):
            fit_models([[1], [2]], [3, 4], ["a", "a"], ["x"], ["1"])
        with self.assertRaisesRegex(ValueError, "unique"):
            predict_model({"expression": ["feature", "x"]}, [[1, 2]], ["x", "x"])

    def test_rejects_complex_arrays_even_when_real_projection_is_finite(self):
        with self.assertRaisesRegex(ValueError, "real"):
            predict_model({"expression": ["feature", "x"]}, np.array([[1.0 + 2j]]), ["x"])
        with self.assertRaisesRegex(ValueError, "real"):
            fit_models([[1], [2]], np.array([3 + 2j, 4 + 0j]), ["a", "b"], ["x"], ["1"])

    def test_pysr_missing_dependency_is_reported_when_requested(self):
        with patch.dict(sys.modules, {"pysr": None}):
            with self.assertRaisesRegex(RuntimeError, "PySR backend unavailable"):
                fit_models([[1], [2]], [3, 4], ["a", "b"], ["x"], ["1"], backend="pysr")

    def test_pysr_uses_group_held_out_fits_and_serializable_sympy_output(self):
        module = ModuleType("pysr")
        fit_values = []

        class FakeRegressor:
            def __init__(self, *, random_state, **kwargs):
                self.seed = random_state

            def fit(self, X, y, *, variable_names):
                self.variable = sympy.Symbol(variable_names[0])
                slope, intercept = np.polyfit(X[:, 0], y, 1)
                self.expression = intercept + slope * self.variable
                fit_values.append((self.seed, tuple(X[:, 0]), tuple(variable_names)))

            def sympy(self):
                return self.expression

        module.PySRRegressor = FakeRegressor
        with patch.dict(sys.modules, {"pysr": module}):
            features = [[value, 2, int(value <= 2)] for value in range(1, 7)]
            models = fit_models(features, [3, 5, 7, 9, 11, 13],
                                ["a", "a", "b", "b", "c", "c"], ["N", "constant", "group_signal"],
                                ["1", "1", "1"], backend="pysr", seed=7)

        self.assertEqual(sorted(fit_values), [
            (7, (1, 2, 3, 4), ("q0", "q2")),
            (7, (1, 2, 3, 4, 5, 6), ("q0", "q2")),
            (7, (1, 2, 5, 6), ("q0", "q2")),
            (7, (3, 4, 5, 6), ("q0",)),
        ])
        self.assertEqual(models[0]["backend"], "pysr")
        self.assertLess(models[0]["cv_rmse_ev"], 1e-10)
        self.assertEqual(models[1]["backend"], "intercept")
        reloaded = json.loads(json.dumps(models[0], allow_nan=False))
        np.testing.assert_allclose(predict_model(reloaded, [[7], [8]], ["N"]), [15, 17])


if __name__ == "__main__":
    unittest.main()
