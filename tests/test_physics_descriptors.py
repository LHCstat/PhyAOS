import copy
import importlib.util
import math
import unittest

from phyaos.physics_descriptors import DESCRIPTOR_UNITS, describe_structure


def example_structure():
    return {
        "cell_angstrom": [[4, 0, 0], [0, 10, 0], [0, 0, 10]],
        "sites": [
            {"element": "Ni", "fractional": [0, 0.5, 0.5]},
            {"element": "O", "fractional": [0.45, 0.53, 0.5]},
        ],
        "vacancies_fractional": [[0, 0.65, 0.5], [0, 0.85, 0.5]],
    }


@unittest.skipUnless(importlib.util.find_spec("ase"), "ASE is required for periodic descriptors")
class PhysicsDescriptorTests(unittest.TestCase):
    def test_two_images_of_one_nickel_form_a_bent_bridge(self):
        features = describe_structure(example_structure(), {})
        first_bond = math.hypot(1.8, 0.3)
        second_bond = math.hypot(2.2, 0.3)
        tilt = (math.atan(0.3 / 1.8) + math.atan(0.3 / 2.2)) / 2
        expected = {
            "vacancy_pair_distance_min": 2.0,
            "vacancy_pair_distance_mean": 2.0,
            "vacancy_pair_inverse_square_mean": 0.25,
            "local_ni_o_ni_angle_mean": math.pi - 2 * tilt,
            "local_octahedral_tilt_mean": tilt,
            "local_ni_coordination_mean": 2.0,
            "local_ni_o_bond_length_distortion_mean": (
                (second_bond - first_bond) / (second_bond + first_bond)
            ) ** 2,
        }
        self.assertEqual(set(features), set(expected))
        self.assertEqual(
            DESCRIPTOR_UNITS,
            {
                "vacancy_pair_distance_min": "angstrom",
                "vacancy_pair_distance_mean": "angstrom",
                "vacancy_pair_inverse_square_mean": "1/angstrom^2",
                "local_ni_o_ni_angle_mean": "radian",
                "local_octahedral_tilt_mean": "radian",
                "local_ni_coordination_mean": "1",
                "local_ni_o_bond_length_distortion_mean": "1",
            },
        )
        for feature, value in expected.items():
            with self.subTest(feature=feature):
                self.assertIsInstance(features[feature], float)
                self.assertAlmostEqual(features[feature], value, places=12)

    def test_vacancy_aggregates_use_each_unordered_pair(self):
        structure = example_structure()
        structure["vacancies_fractional"].append([0, 0.95, 0.5])
        features = describe_structure(structure, {})
        self.assertAlmostEqual(features["vacancy_pair_distance_min"], 1.0)
        self.assertAlmostEqual(features["vacancy_pair_distance_mean"], 2.0)
        self.assertAlmostEqual(features["vacancy_pair_inverse_square_mean"], 49 / 108)

    def test_skew_cell_uses_the_true_minimum_image(self):
        structure = example_structure()
        structure["cell_angstrom"][1] = [3.5, 8, 0]
        structure["sites"][1]["fractional"] = [0.45, 0.5, 0.5]
        structure["vacancies_fractional"] = [[0, 0.4, 0.5], [0.49, 0.89, 0.5]]
        features = describe_structure(structure, {})
        # Fractional difference (0.49, 0.49, 0) gives (3.675, 3.92, 0) before
        # applying the shortest image shift, which subtracts the first cell vector.
        self.assertAlmostEqual(features["vacancy_pair_distance_min"], math.hypot(0.325, 3.92))
        self.assertAlmostEqual(features["local_ni_o_ni_angle_mean"], math.pi)

    def test_origin_periodic_images_order_and_cartesian_rotation_preserve_descriptors(self):
        original = example_structure()
        transformed = copy.deepcopy(original)
        transformed["sites"].reverse()
        transformed["vacancies_fractional"].reverse()
        positions = [site["fractional"] for site in transformed["sites"]]
        positions.extend(transformed["vacancies_fractional"])
        for index, point in enumerate(positions):
            point[0] += 0.37 + index
            point[1] += 0.13 - 2 * index
            point[2] -= 0.48 + index
        cos_angle, sin_angle = math.cos(0.81), math.sin(0.81)
        transformed["cell_angstrom"] = [
            [x * cos_angle - z * sin_angle, y, x * sin_angle + z * cos_angle]
            for x, y, z in transformed["cell_angstrom"]
        ]
        transformed_features = describe_structure(transformed, {})
        for feature, value in describe_structure(original, {}).items():
            with self.subTest(feature=feature):
                self.assertAlmostEqual(transformed_features[feature], value, places=12)

    def test_rejects_singular_cell_and_coincident_periodic_positions(self):
        for case in ("singular", "duplicate_sites", "duplicate_vacancies", "occupied_vacancy"):
            with self.subTest(case=case):
                structure = example_structure()
                if case == "singular":
                    structure["cell_angstrom"][1] = [8, 0, 0]
                elif case == "duplicate_sites":
                    structure["sites"].append({"element": "La", "fractional": [1, 0.5, -0.5]})
                elif case == "duplicate_vacancies":
                    structure["vacancies_fractional"][1] = [-1, 1.65, 0.5]
                else:
                    structure["vacancies_fractional"][1] = [0.45, 0.53, 1.5]
                with self.assertRaisesRegex(ValueError, "cell" if case == "singular" else "coincident"):
                    describe_structure(structure, {})

    def test_rejects_invalid_geometry_fields(self):
        for key, value in (
            ("cell_angstrom", [[4, 0, 0], [0, float("inf"), 0], [0, 0, 10]]),
            ("sites", [{"element": "X", "fractional": [0, 0, 0]}]),
            ("sites", [{"element": "O", "fractional": [0, 0]}]),
            ("vacancies_fractional", [[0, 0.65, 0.5]]),
            ("vacancies_fractional", [[0, 0.65, 0.5], [0, None, 0.5]]),
        ):
            with self.subTest(key=key, value=value):
                structure = example_structure()
                structure[key] = value
                with self.assertRaisesRegex(ValueError, "cell|sites|vacancies"):
                    describe_structure(structure, {})

    def test_rejects_nonpositive_or_nonfinite_settings(self):
        for setting in ("ni_o_cutoff_angstrom", "vacancy_neighborhood_angstrom"):
            for value in (0, -1, float("inf"), float("nan"), True, "2.5"):
                with self.subTest(setting=setting, value=value):
                    with self.assertRaisesRegex(ValueError, setting):
                        describe_structure(example_structure(), {setting: value})

    def test_requires_structural_evidence_for_local_descriptors(self):
        structure = example_structure()
        with self.assertRaisesRegex(ValueError, "bridg"):
            describe_structure(structure, {"ni_o_cutoff_angstrom": 2.0})
        with self.assertRaisesRegex(ValueError, "local Ni"):
            describe_structure(structure, {"vacancy_neighborhood_angstrom": 0.1})

        structure["sites"].append({"element": "Ni", "fractional": [0.45, 0.66, 0.5]})
        with self.assertRaisesRegex(ValueError, "bridg"):
            describe_structure(structure, {})

    def test_requires_enough_bonds_to_resolve_distortion_for_each_local_nickel(self):
        structure = example_structure()
        structure["sites"].append({"element": "Ni", "fractional": [0, 0.22, 0.5]})
        with self.assertRaisesRegex(ValueError, "distortion"):
            describe_structure(structure, {})
