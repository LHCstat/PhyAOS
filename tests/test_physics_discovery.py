from contextlib import redirect_stdout
import importlib.util
import io
import json
from copy import deepcopy
from pathlib import Path
import runpy
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch


EXAMPLE = Path(__file__).resolve().parents[1] / "examples" / "physics_discovery" / "synthetic.py"
dataset = runpy.run_path(str(EXAMPLE))["dataset"]


@unittest.skipUnless(all(importlib.util.find_spec(name) for name in ("ase", "numpy", "sympy")),
                     "install the research extra")
class PhysicsDiscoveryTests(unittest.TestCase):
    def test_synthetic_unknown_supercell_and_holdout_labels_cannot_select_model(self):
        from phyaos.physics_discovery import discover

        source = dataset()
        report, _ = discover(source)
        self.assertEqual(report["train_groups"], ["train-a", "train-b", "train-c"])
        self.assertEqual(report["data_classification"], "synthetic")
        self.assertTrue(report["selected"]["equation"].startswith("E / eV ="))
        self.assertEqual(report["holdout"]["groups"], ["held-d"])
        self.assertLess(report["holdout"]["rmse_ev"], 1e-9)
        self.assertGreater(report["holdout"]["intercept_rmse_ev"], 0.1)
        self.assertEqual({row["id"] for row in report["followup_configurations"]},
                         {"new-cell", "different-pair"})
        for row in source["samples"]:
            if row["split"] == "holdout":
                row["energy_ev"] += 12
        relabeled, _ = discover(source)
        self.assertEqual(report["selected"], relabeled["selected"])
        self.assertEqual(report["models"], relabeled["models"])
        self.assertAlmostEqual(relabeled["holdout"]["rmse_ev"], 12)

    def test_compares_fixed_physical_baselines_without_refitting_on_holdout(self):
        from phyaos.physics_discovery import discover

        source = dataset()
        source["feature_phase"] = "initial"
        source["cluster_expansion"] = {
            "source": "synthetic declared pair and triplet correlations",
            "columns": ["pair_shell_1", "triplet_shell_1"],
        }
        for index, row in enumerate(source["samples"]):
            row["cluster_correlations"] = [(index % 3) / 3, (index % 4) / 4]
        report, _ = discover(source)
        self.assertEqual(report["feature_phase"], "initial")
        references = report["model_comparison"]
        self.assertEqual(set(references), {"intercept", "distance", "local_structure", "cluster_expansion"})
        self.assertLess(references["distance"]["holdout"]["rmse_ev"], 1e-9)
        self.assertGreater(references["local_structure"]["holdout"]["rmse_ev"], 0.05)
        self.assertEqual(len(references["cluster_expansion"]["model"]["cv_fold_rmse_ev"]), 3)
        self.assertEqual(references["distance"]["holdout"]["rmse_by_group_ev"].keys(), {"held-d"})
        for row in source["samples"]:
            if row["split"] == "holdout":
                row["energy_ev"] += 5
        relabeled, _ = discover(source)
        for name in references:
            self.assertEqual(references[name]["model"], relabeled["model_comparison"][name]["model"])
        self.assertAlmostEqual(relabeled["model_comparison"]["distance"]["holdout"]["rmse_ev"], 5)

    def test_rejects_mixed_geometry_phases_and_conflicting_orbit_groups(self):
        from phyaos.physics_discovery import discover

        source = dataset()
        source["feature_phase"] = "initial"
        source["samples"][-1]["feature_phase"] = "relaxed"
        with self.assertRaisesRegex(ValueError, "feature_phase"):
            discover(source)
        source = dataset()
        source["samples"][0]["configuration_orbit"] = "periodic-occupation-1"
        source["samples"][-1]["configuration_orbit"] = "periodic-occupation-1"
        with self.assertRaisesRegex(ValueError, "configuration_orbit.*groups"):
            discover(source)

    def test_detects_periodic_translation_between_training_and_holdout(self):
        from phyaos.physics_discovery import discover

        source = dataset()
        alias = deepcopy(source["samples"][0]["structure"])
        delta = (0.13, 0.731, -0.43)
        coordinates = alias["vacancies_fractional"] + [site["fractional"] for site in alias["sites"]]
        for vector in coordinates:
            vector[:] = [a + b for a, b in zip(vector, delta, strict=True)]
        source["samples"][-1]["structure"] = alias
        with self.assertRaisesRegex(ValueError, "Same supplied structure.*both train and holdout"):
            discover(source)

    def test_rejects_equivalent_cell_basis_changes_and_mixed_candidate_phase(self):
        from phyaos.physics_discovery import discover

        source = dataset()
        alias = deepcopy(source["samples"][0]["structure"])
        original_cell = deepcopy(alias["cell_angstrom"])
        alias["cell_angstrom"][0] = [a + b for a, b in zip(original_cell[0], original_cell[1], strict=True)]
        for vector in alias["vacancies_fractional"] + [row["fractional"] for row in alias["sites"]]:
            vector[1] -= vector[0]
        source["samples"][-1]["structure"] = alias
        with self.assertRaisesRegex(ValueError, "Same supplied structure.*both train and holdout"):
            discover(source)
        source = dataset()
        source["feature_phase"] = "initial"
        source["candidate_configurations"][0]["feature_phase"] = "relaxed"
        with self.assertRaisesRegex(ValueError, "feature_phase"):
            discover(source)

    def test_rejects_supercell_family_and_sample_id_leakage(self):
        from phyaos.physics_discovery import discover

        source = dataset()
        source["samples"][-1]["group"] = "train-a"
        with self.assertRaisesRegex(ValueError, "both train and holdout"):
            discover(source)
        source = dataset()
        source["samples"][-1]["id"] = source["samples"][0]["id"]
        with self.assertRaisesRegex(ValueError, "Duplicate"):
            discover(source)
        source = dataset()
        source["samples"][-1]["structure"] = source["samples"][0]["structure"]
        with self.assertRaisesRegex(ValueError, "Same supplied structure.*both train and holdout"):
            discover(source)
        alias = deepcopy(source["samples"][0]["structure"])
        alias["cell_angstrom"][0][0] = 4.0
        alias["sites"].reverse()
        alias["vacancies_fractional"][0][1] += 1.0
        alias["ignored_metadata"] = "same geometry"
        source["samples"][-1]["structure"] = alias
        with self.assertRaisesRegex(ValueError, "Same supplied structure.*both train and holdout"):
            discover(source)
        original = source["samples"][0]["structure"]
        original["vacancies_fractional"][0][0] = 0.1234567890125
        alias = deepcopy(original)
        alias["vacancies_fractional"][0][0] = 1.1234567890125
        source["samples"][-1]["structure"] = alias
        with self.assertRaisesRegex(ValueError, "Same supplied structure.*both train and holdout"):
            discover(source)

    def test_cli_export_keeps_targets_out_of_seed_and_scoring_is_reproducible(self):
        from phyaos.runtime import git

        with TemporaryDirectory() as temporary:
            root = Path(temporary)
            request = root / "data.json"
            request.write_text(json.dumps(dataset()), encoding="utf-8")
            exported = root / "experiment"
            result = subprocess.run(
                [sys.executable, "-B", "-m", "phyaos", "discover", str(request),
                 "--autoresearch-dir", str(exported)],
                text=True, capture_output=True, check=True, timeout=45,
            )
            report = json.loads(result.stdout)
            self.assertLess(report["holdout"]["rmse_ev"], 1e-9)
            seed = exported / "seed"
            self.assertEqual(git(seed, "ls-tree", "--name-only", "HEAD"), "experiment.py")
            self.assertNotIn("held-d", (seed / "experiment.py").read_text(encoding="utf-8"))
            for split in ("train", "holdout"):
                cases = json.loads((exported / f"{split}.json").read_text(encoding="utf-8"))
                predicted = subprocess.check_output(
                    [sys.executable, "-I", str(seed / "experiment.py")],
                    input=json.dumps(cases["inputs"]), text=True, timeout=15,
                )
                evaluation = subprocess.check_output(
                    [sys.executable, "-I", str(exported / "evaluate.py")],
                    input=json.dumps({"cases": cases, "predictions": json.loads(predicted)}),
                    text=True, timeout=15,
                )
                self.assertLess(json.loads(evaluation)["score"], 1e-9)

    def test_exported_constant_seed_can_be_improved_via_the_optimize_cli(self):
        from phyaos.__main__ import main
        from phyaos.physics_autoresearch import export_autoresearch
        from phyaos.physics_discovery import discover

        report, cases = discover(dataset(), max_terms=0)
        proposal = (
            "import json, sys\n"
            "rows = json.load(sys.stdin)\n"
            "assert all('targets' not in row and 'energy_ev' not in row for row in rows)\n"
            "print(json.dumps([1.1 + 2.6 * row['vacancy_pair_inverse_square_mean'] for row in rows]))\n"
        )
        with TemporaryDirectory() as temporary:
            root = Path(temporary)
            export = root / "lab"
            export_autoresearch(export, report, cases)
            adapter = root / "local_agent.py"
            adapter.write_text(
                "import json, sys\nfrom pathlib import Path\n"
                "prompt = sys.stdin.read()\n"
                "assert 'held-d' not in prompt\n"
                f"Path('experiment.py').write_text({proposal!r}, encoding='utf-8')\n"
                "print(json.dumps({'type':'result','subtype':'success','result':'updated'}))\n",
                encoding="utf-8",
            )
            output = io.StringIO()
            with patch("phyaos.runtime.resolve_command", return_value=[sys.executable, str(adapter)]):
                with redirect_stdout(output):
                    status = main([
                        "--state-dir", str(root / "state"), "optimize", str(export / "problem.md"),
                        "--backend", "claude", "--repo", str(export / "seed"),
                        "--evaluator", str(export / "evaluate.py"),
                        "--train-cases", str(export / "train.json"),
                        "--holdout-cases", str(export / "holdout.json"),
                        "--case-inputs-only", "--iterations", "1", "--trust-local-code",
                    ])
        self.assertEqual(status, 0, output.getvalue())
        lab = json.loads(output.getvalue())
        self.assertEqual(lab["attempts"][0]["decision"], "accepted")
        self.assertGreater(lab["holdout"]["baseline"]["score"], 0.1)
        self.assertLess(lab["holdout"]["selected"]["score"], 1e-9)


if __name__ == "__main__":
    unittest.main()
