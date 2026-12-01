import cmath
import json
import math
import platform
from pathlib import Path
import subprocess
import sys
import unittest

import numpy as np


ROOT = Path(__file__).resolve().parents[1]


def _haar_phases(seed, shape):
    return np.exp(1j * np.random.default_rng(seed).uniform(0, math.tau, size=shape))


def _wavefunction_evidence(case):
    """Generate independent test evidence from normalized scalar links."""
    nx, ny = case["mesh"]
    variant = case["variant"]
    eigenstates = {}
    gaps = []
    gauges = _haar_phases(case.get("gauge_seed", 0), (nx, ny, 3))
    for x in range(nx):
        for y in range(ny):
            if variant == "atomic":
                hamiltonian = np.diag([-2, 0, 2])
            else:
                hopping = -cmath.rect(1, -math.tau * x / nx)
                if variant == "reversed_boundary":
                    hopping = hopping.conjugate()
                a, b, c = [-2 * math.cos(math.tau * (y / ny - j / 3)) for j in (1, 2, 3)]
                hamiltonian = [[a, -1, hopping], [-1, b, -1], [hopping.conjugate(), -1, c]]
            energies, vectors = np.linalg.eigh(hamiltonian)
            eigenstates[x, y] = vectors * gauges[x, y]
            gaps.extend(np.diff(energies))

    phases = np.zeros((nx, ny, 3))
    min_overlaps = np.ones(3)
    for x in range(nx):
        for y in range(ny):
            xp, yp = (x + 1) % nx, (y + 1) % ny
            corners = [(x, y), (xp, y), (xp, yp), (x, yp)]
            for band in range(3):
                loop = 1.0
                for start, end in zip(corners, corners[1:] + corners[:1]):
                    overlap = np.vdot(eigenstates[start][:, band], eigenstates[end][:, band])
                    min_overlaps[band] = min(min_overlaps[band], abs(overlap))
                    loop *= overlap / abs(overlap)
                phases[x, y, band] = cmath.phase(loop)
    return {
        **{key: case[key] for key in ("id", "mesh", "variant")},
        "phases_rad": phases.tolist(),
        "raw_chern": (phases.sum(axis=(0, 1)) / math.tau).tolist(),
        "min_direct_gap_t": float(min(gaps)),
        "min_link_overlap": min_overlaps.tolist(),
    }


def _request(*cases):
    return {
        "cases": list(cases),
        "predictions": {
            "schema_version": 1,
            "engine": {"python": platform.python_version(), "numpy": np.__version__},
            "cases": [_wavefunction_evidence(case) for case in cases],
        },
    }


class FhsEvaluatorTests(unittest.TestCase):
    def _run_evaluator(self, request):
        completed = subprocess.run(
            [sys.executable, "-m", "phyaos.fhs_evaluator"], cwd=ROOT,
            input=request if isinstance(request, str) else json.dumps(request),
            text=True, capture_output=True, check=False, timeout=15,
        )
        self.assertEqual(completed.returncode, 0, completed.stderr)
        self.assertEqual(completed.stderr, "")
        result = json.loads(completed.stdout)
        self.assertEqual(set(result), {"status", "checks", "metrics"})
        json.dumps(result, allow_nan=False)
        return result

    def assert_rejected(self, result, check_name):
        self.assertEqual(result["status"], "rejected")
        failed_checks = [check for check in result["checks"] if not check["passed"]]
        self.assertIn(check_name, [check["name"] for check in failed_checks])
        self.assertTrue(all(check.get("detail") for check in failed_checks))

    def test_independent_wavefunctions_qualify_with_paper_and_control_signs(self):
        cases = [
            {"id": "figure-a", "variant": "paper", "mesh": [3, 9]},
            {"id": "figure-b", "variant": "paper", "mesh": [9, 27]},
            {"id": "gauge", "variant": "paper", "mesh": [3, 9], "gauge_seed": 93031},
            {"id": "boundary", "variant": "reversed_boundary", "mesh": [3, 9]},
            {"id": "atomic", "variant": "atomic", "mesh": [2, 5]},
        ]
        request = _request(*cases)
        request["predictions"]["cases"].reverse()
        result = self._run_evaluator(request)
        self.assertEqual(result["status"], "qualified", result["checks"])
        reference = {"figure-a": [1, -2, 1], "figure-b": [1, -2, 1], "gauge": [1, -2, 1],
                     "boundary": [-1, 2, -1], "atomic": [0, 0, 0]}
        for case_id, counts in reference.items():
            metrics = result["metrics"]["cases"][case_id]
            self.assertEqual(metrics["reference_chern"], counts)
            self.assertLess(metrics["max_abs_phase_error_rad"], 1e-12)

    def test_rejects_wrapped_orientation_error_even_with_correct_raw_totals(self):
        request = _request({"id": "figure-a", "variant": "paper", "mesh": [3, 9]})
        evidence = request["predictions"]["cases"][0]
        evidence["phases_rad"] = (-np.array(evidence["phases_rad"])).tolist()
        result = self._run_evaluator(request)
        self.assert_rejected(result, "phases_rad")
        self.assert_rejected(result, "raw_chern_from_phases")

    def test_rejects_forged_phases_with_correct_totals(self):
        request = _request({"id": "figure-a", "variant": "paper", "mesh": [3, 9]})
        evidence = request["predictions"]["cases"][0]
        forged = (math.tau * np.array(evidence["raw_chern"]) / 27).tolist()
        evidence["phases_rad"] = [[forged] * 9 for _ in range(3)]
        self.assert_rejected(self._run_evaluator(request), "phases_rad")

    def test_rejects_nonperiodic_data_on_either_seam_with_diagnostic_location(self):
        case = {"id": "figure-a", "variant": "paper", "mesh": [3, 9]}
        for x, y in [(2, 0), (0, 8)]:
            with self.subTest(x=x, y=y):
                request = _request(case)
                request["predictions"]["cases"][0]["phases_rad"][x][y][1] = 0.0
                result = self._run_evaluator(request)
                self.assert_rejected(result, "phases_rad")
                self.assertEqual(result["metrics"]["cases"]["figure-a"]["max_phase_error_index"], [x, y, 1])

    def test_rejects_forged_gap_overlap_and_raw_chern(self):
        request = _request({"id": "figure-b", "variant": "paper", "mesh": [9, 27]})
        evidence = request["predictions"]["cases"][0]
        evidence["raw_chern"][1] *= -1
        evidence["min_direct_gap_t"] *= 0.5
        evidence["min_link_overlap"][0] *= 0.5
        result = self._run_evaluator(request)
        for check_name in ("raw_chern", "min_direct_gap_t", "min_link_overlap"):
            self.assert_rejected(result, check_name)

    def test_rejects_ragged_nonfinite_coercible_nonprincipal_or_missing_values(self):
        case = {"id": "atomic", "variant": "atomic", "mesh": [1, 2]}
        malformed = [
            ("phases_rad", [[[0, 0, 0], [0, 0]]]),
            ("phases_rad", [[[0, 0, 0], [0, 0, False]]]),
            ("phases_rad", [[[0, 0, 0], [0, 0, "0"]]]),
            ("phases_rad", [[[0, 0, 0], [0, 0, -math.pi]]]),
            ("phases_rad", [[[0, 0, 0], [0, 0, math.tau]]]),
            ("raw_chern", [0, 0, 10 ** 350]),
            ("raw_chern", [0, 0, False]),
            ("min_direct_gap_t", "2.0"),
            ("min_direct_gap_t", 0),
            ("min_link_overlap", [1, 1, True]),
            ("min_link_overlap", [1, 0, 1]),
        ]
        for field, invalid_value in malformed:
            with self.subTest(field=field, invalid_value=invalid_value):
                request = _request(case)
                request["predictions"]["cases"][0][field] = invalid_value
                self.assert_rejected(self._run_evaluator(request), "case_evidence")
        request = _request(case)
        del request["predictions"]["cases"][0]["min_link_overlap"]
        self.assert_rejected(self._run_evaluator(request), "case_evidence")

    def test_rejects_malformed_or_ambiguous_json_with_one_strict_verdict(self):
        for encoded in ("", "{", "{} {}", '{"cases": [], "cases": []}', "NaN", "Infinity", "-Infinity"):
            with self.subTest(encoded=encoded):
                self.assert_rejected(self._run_evaluator(encoded), "json_input")

    def test_rejects_bad_schema_or_missing_extra_and_duplicate_case_ids(self):
        case = {"id": "atomic", "variant": "atomic", "mesh": [1, 2]}
        request = _request(case)
        request["predictions"]["schema_version"] = True
        self.assert_rejected(self._run_evaluator(request), "request_schema")
        request = _request(case)
        request["predictions"]["engine"]["numpy"] = 123
        self.assert_rejected(self._run_evaluator(request), "request_schema")
        request = _request(case)
        request["cases"].append(case)
        self.assert_rejected(self._run_evaluator(request), "request_schema")
        request = _request(case)
        evidence = request["predictions"]["cases"][0]
        request["predictions"]["cases"].append(evidence)
        self.assert_rejected(self._run_evaluator(request), "request_schema")
        request = _request(case)
        request["predictions"]["cases"][0]["id"] = "unsolicited"
        self.assert_rejected(self._run_evaluator(request), "case_ids")

    def test_rejects_mismatched_or_coercible_prediction_metadata(self):
        case = {"id": "atomic", "variant": "atomic", "mesh": [1, 2]}
        for field, value in [("mesh", [True, 2]), ("mesh", [1, 2.0]), ("variant", "paper")]:
            with self.subTest(field=field, value=value):
                request = _request(case)
                request["predictions"]["cases"][0][field] = value
                self.assert_rejected(self._run_evaluator(request), "case_evidence")

    def test_rejects_a_negative_gauge_seed_in_the_frozen_request(self):
        request = _request({"id": "atomic", "variant": "atomic", "mesh": [1, 2]})
        request["cases"][0]["gauge_seed"] = -1
        self.assert_rejected(self._run_evaluator(request), "case_evidence")
