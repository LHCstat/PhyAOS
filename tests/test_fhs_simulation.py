import json
from pathlib import Path
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest

import numpy as np


SIMULATION = Path(__file__).resolve().parents[1] / "phyaos" / "fhs_simulation.py"


class FHSSimulationTests(unittest.TestCase):
    def setUp(self):
        directory = self.enterContext(TemporaryDirectory())
        self.script = Path(directory) / "simulate.py"
        self.assertTrue(SIMULATION.is_file(), "The standalone candidate script is missing")
        shutil.copyfile(SIMULATION, self.script)

    def run_candidate(self, request):
        return subprocess.run(
            [sys.executable, "-I", str(self.script)],
            input=json.dumps(request),
            capture_output=True,
            text=True,
            cwd=self.script.parent,
            timeout=20,
        )

    def simulate_cases(self, *cases):
        result = self.run_candidate({"cases": list(cases)})
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stderr, "")
        payload = json.loads(result.stdout)
        self.assertEqual(payload["schema_version"], 1)
        self.assertTrue(payload["engine"]["python"])
        self.assertTrue(payload["engine"]["numpy"])
        self.assertEqual(len(payload["cases"]), len(cases))
        for request, output in zip(cases, payload["cases"], strict=True):
            self.assertEqual(output["id"], request["id"])
            self.assertEqual(output["mesh"], request["mesh"])
            self.assertEqual(output["variant"], request["variant"])
        return payload["cases"]

    def test_reproduces_paper_meshes_for_all_bands(self):
        cases = (
            {"id": "coarse", "mesh": [3, 9], "variant": "paper"},
            {"id": "fine", "mesh": [9, 27], "variant": "paper"},
        )
        # Cross-checked by evaluating the oriented links individually with np.vdot.
        expected = (
            (2.2440768591, [0.585217033465, 0.414683701100, 0.404694486240]),
            (0.2727908322, [0.892452073575, 0.894626946203, 0.892662209296]),
        )
        for output, (middle_max, min_overlaps) in zip(self.simulate_cases(*cases), expected, strict=True):
            with self.subTest(mesh=output["mesh"]):
                phases = np.array(output["phases_rad"])
                overlaps = np.array(output["min_link_overlap"])
                self.assertEqual(phases.shape, (*output["mesh"], 3))
                self.assertTrue(np.all(np.isfinite(phases)))
                self.assertTrue(np.all((-np.pi < phases) & (phases <= np.pi)))
                self.assertAlmostEqual(np.max(np.abs(phases[:, :, 1])), middle_max, places=9)
                self.assertAlmostEqual(output["min_direct_gap_t"], 3 - np.sqrt(3), places=12)
                self.assertEqual(overlaps.shape, (3,))
                np.testing.assert_allclose(overlaps, min_overlaps, atol=1e-12, rtol=0)
                np.testing.assert_allclose(output["raw_chern"], [1, -2, 1], atol=1e-12, rtol=0)
                np.testing.assert_allclose(
                    output["raw_chern"], phases.sum(axis=(0, 1)) / (2 * np.pi), atol=1e-12, rtol=0
                )

    def test_boundary_conjugation_reverses_every_plaquette(self):
        paper, reversed_boundary = self.simulate_cases(
            {"id": "reference", "mesh": [4, 11], "variant": "paper"},
            {"id": "reversed", "mesh": [4, 11], "variant": "reversed_boundary"},
        )
        np.testing.assert_allclose(
            reversed_boundary["phases_rad"], -np.array(paper["phases_rad"]), atol=1e-12, rtol=0
        )
        np.testing.assert_allclose(reversed_boundary["raw_chern"], [-1, 2, -1], atol=1e-12, rtol=0)
        self.assertAlmostEqual(reversed_boundary["min_direct_gap_t"], paper["min_direct_gap_t"])
        np.testing.assert_allclose(reversed_boundary["min_link_overlap"], paper["min_link_overlap"])

    def test_atomic_eigenstates_are_flat_under_a_random_gauge(self):
        (atomic,) = self.simulate_cases(
            {"id": "atomic", "mesh": [3, 9], "variant": "atomic", "gauge_seed": 0}
        )
        np.testing.assert_allclose(atomic["phases_rad"], np.zeros((3, 9, 3)), atol=1e-12, rtol=0)
        np.testing.assert_allclose(atomic["raw_chern"], [0, 0, 0], atol=1e-12, rtol=0)
        np.testing.assert_allclose(atomic["min_link_overlap"], [1, 1, 1], atol=1e-12, rtol=0)
        self.assertEqual(atomic["min_direct_gap_t"], 2.0)

    def test_pointwise_band_gauges_preserve_the_paper_result(self):
        reference, *gauged = self.simulate_cases(
            {"id": "reference", "mesh": [3, 9], "variant": "paper"},
            {"id": "gauge-0", "mesh": [3, 9], "variant": "paper", "gauge_seed": 0},
            {"id": "gauge-7", "mesh": [3, 9], "variant": "paper", "gauge_seed": 7},
        )
        for result in gauged:
            with self.subTest(case=result["id"]):
                for key in ("phases_rad", "raw_chern", "min_direct_gap_t", "min_link_overlap"):
                    np.testing.assert_allclose(result[key], reference[key], atol=1e-12, rtol=0)

    def test_plaquette_at_branch_cut_stays_positive_pi_under_gauge_change(self):
        reference, gauged = self.simulate_cases(
            {"id": "reference", "mesh": [2, 79], "variant": "paper"},
            {"id": "gauged", "mesh": [2, 79], "variant": "paper", "gauge_seed": 0},
        )
        self.assertEqual(reference["phases_rad"][1][13][0], np.pi)
        self.assertEqual(gauged["phases_rad"][1][13][0], np.pi)
        np.testing.assert_allclose(gauged["phases_rad"], reference["phases_rad"], atol=1e-12, rtol=0)
        np.testing.assert_allclose(gauged["raw_chern"], reference["raw_chern"], atol=1e-12, rtol=0)

    def test_rejects_invalid_requests_without_partial_output(self):
        case = {"id": "reference", "mesh": [3, 9], "variant": "paper"}
        invalid_requests = [
            [],
            {"cases": {}},
            {"cases": [None]},
            {"cases": [{**case, "id": 1}]},
            {"cases": [{**case, "mesh": [3]}]},
            {"cases": [{**case, "mesh": [0, 9]}]},
            {"cases": [{**case, "mesh": [True, 9]}]},
            {"cases": [{**case, "mesh": [3, 9.0]}]},
            {"cases": [{**case, "mesh": [3, float("inf")]}]},
            {"cases": [{**case, "gauge_seed": -1}]},
            {"cases": [{**case, "gauge_seed": True}]},
            {"cases": [{**case, "gauge_seed": None}]},
            {"cases": [case, {**case, "variant": "unrecognized"}]},
        ]
        for request in invalid_requests:
            with self.subTest(request=request):
                result = self.run_candidate(request)
                self.assertNotEqual(result.returncode, 0)
                self.assertEqual(result.stdout, "")
                self.assertTrue(result.stderr)


class FHSNumericalGuardTests(unittest.TestCase):
    def test_rejects_degenerate_bands(self):
        from phyaos.fhs_simulation import _calculate_fhs

        matrices = np.broadcast_to(np.diag([-2.0, -2.0, 2.0]), (2, 2, 3, 3))
        with self.assertRaisesRegex(ValueError, "degenerate"):
            _calculate_fhs(matrices, gauge_seed=None)

    def test_rejects_orthogonal_or_nearly_orthogonal_neighboring_eigenstates(self):
        from phyaos.fhs_simulation import _calculate_fhs

        diagonal = np.diag([-2.0, 0.0, 2.0])
        for cosine in (0.0, 1e-14):
            with self.subTest(cosine=cosine):
                sine = np.sqrt(1 - cosine**2)
                rotation = np.array([[cosine, -sine, 0.0], [sine, cosine, 0.0], [0.0, 0.0, 1.0]])
                matrices = np.array([[diagonal], [rotation @ diagonal @ rotation.T]])
                with self.assertRaisesRegex(ValueError, "overlap"):
                    _calculate_fhs(matrices, gauge_seed=None)

    def test_rejects_nonfinite_hamiltonians(self):
        from phyaos.fhs_simulation import _calculate_fhs

        matrices = np.broadcast_to(np.diag([np.nan, 0.0, 2.0]), (2, 2, 3, 3))
        with self.assertRaisesRegex(ValueError, "nonfinite"):
            _calculate_fhs(matrices, gauge_seed=None)
