from copy import deepcopy
import hashlib
import importlib.util
import json
from pathlib import Path
import runpy
import unittest


EXAMPLE = Path(__file__).resolve().parents[1] / "examples" / "physics_discovery" / "synthetic.py"


class SciencePluginsTests(unittest.TestCase):
    @unittest.skipUnless(importlib.util.find_spec("sympy"), "install the research extra")
    def test_checks_fixed_fhs_hamiltonian(self):
        from phyaos.science_plugins import symbolic_fhs_checks

        evidence = symbolic_fhs_checks()
        self.assertEqual(evidence["classification"], "symbolic_algebra")
        self.assertEqual(evidence["status"], "pass")
        self.assertEqual(evidence["checks"], {"hermiticity": True, "trace": True})
        self.assertEqual(evidence["model"]["flux"], "1/3")
        self.assertEqual(evidence["model"]["dimension"], 3)
        self.assertEqual(evidence["residuals"]["trace"], "0")

    @unittest.skipUnless(all(importlib.util.find_spec(name) for name in ("ase", "numpy", "sympy")),
                         "install the research extra")
    def test_preserves_materials_provenance_and_independent_holdout(self):
        from phyaos.science_plugins import materials_evidence

        source = runpy.run_path(str(EXAMPLE))["dataset"]()
        source["target_reference"] = "synthetic vacancy-pair energy ΔE"
        serialized = json.dumps(source, sort_keys=True, separators=(",", ":"))
        evidence = materials_evidence(source)
        self.assertEqual(evidence["classification"], "supplied_dataset_analysis")
        self.assertEqual(evidence["dataset_sha256"], hashlib.sha256(serialized.encode()).hexdigest())
        self.assertEqual(evidence["target"], {"unit": "eV", "reference": "synthetic vacancy-pair energy ΔE"})
        self.assertEqual(evidence["selected_model"]["backend"], "sparse")
        self.assertEqual(evidence["train_groups"], ["train-a", "train-b", "train-c"])
        self.assertEqual(evidence["train_count"], 9)
        self.assertEqual(evidence["holdout"]["status"], "evaluated")
        self.assertEqual(evidence["holdout"]["groups"], ["held-d"])
        self.assertTrue(evidence["holdout"]["improves_over_intercept"])
        self.assertLess(evidence["holdout"]["rmse_ev"], 1e-9)

    def test_reports_copied_history_when_latest_allocation_completed(self):
        from phyaos.science_plugins import slurm_observations

        observations = [
            {"observed_at": "2026-11-30T19:00-05:00", "records": [
                {"JobID": "42", "State": "PENDING", "ExitCode": "0:0"},
            ]},
            {"observed_at": "2026-12-01T00:05:00Z", "records": [
                {"JobID": "42", "State": "COMPLETED", "ExitCode": "0:0"},
                {"JobID": "42.batch", "State": "FAILED", "ExitCode": "0:9"},
            ]},
            {"observed_at": "2026-12-01T08:10:00+08:00", "records": [
                {"JobID": "42", "State": "COMPLETED", "ExitCode": "0:0", "DerivedExitCode": "0:0"},
                {"JobID": "42.batch", "State": "COMPLETED", "ExitCode": "0:0"},
            ]},
        ]
        original = deepcopy(observations)
        result = slurm_observations({"job_id": "42", "observations": observations})
        observations[0]["records"][0]["State"] = "RUNNING"
        self.assertEqual(result["classification"], "copied_scheduler_evidence")
        self.assertEqual(result["job_id"], "42")
        self.assertEqual([row["status"] for row in result["observations"]],
                         ["pending", "failed", "scheduler_completed"])
        self.assertEqual([row["observed_at"] for row in result["observations"]],
                         [row["observed_at"] for row in original])
        self.assertEqual([row["records"] for row in result["observations"]],
                         [row["records"] for row in original])
        self.assertEqual(result["observations"][1]["checker_result"]["failed_records"], ["42.batch"])
        self.assertEqual(result["latest"], result["observations"][-1])

    def test_keeps_truncated_pending_record_unknown(self):
        from phyaos.science_plugins import slurm_observations

        result = slurm_observations({"job_id": "42", "observations": [{
            "observed_at": "2026-12-01T00:00:00Z", "records": [
                {"JobID": "42", "State": "RUNNING", "ExitCode": "0:0"},
                {"JobID": "42.ba+", "State": "RUNNING", "ExitCode": "0:0"},
            ],
        }]})
        self.assertEqual(result["latest"]["status"], "unknown")
        self.assertEqual(result["latest"]["checker_result"]["truncated_ids"], ["42.ba+"])

    def test_rejects_ambiguous_or_unordered_observation_times(self):
        from phyaos.science_plugins import slurm_observations

        first = "2026-12-01T00:00:00Z"
        invalid_times = [
            ("2026-12-01T00:00:00", "time zone"),
            ("2026-12-01T01:00:00+00:60", "time zone"),
            ("2026-12-01T00:00:00.00+00:00", "strictly increasing"),
            ("2026-12-01T07:59:00+08:00", "strictly increasing"),
        ]
        for second, message in invalid_times:
            with self.subTest(second=second), self.assertRaisesRegex(ValueError, message):
                slurm_observations({"job_id": "42", "observations": [
                    {"observed_at": timestamp, "records": []} for timestamp in (first, second)
                ]})

    def test_orders_submicrosecond_observations(self):
        from phyaos.science_plugins import slurm_observations

        observations = [
            {"observed_at": f"2026-12-01T00:00:00.00000000{nano}Z", "records": []}
            for nano in (1, 2)
        ]
        result = slurm_observations({"job_id": "42", "observations": observations})
        self.assertEqual(result["latest"]["observed_at"], observations[-1]["observed_at"])
        self.assertEqual(result["latest"]["status"], "unknown")

    def test_rejects_empty_observation_log_and_invalid_copied_rows(self):
        from phyaos.science_plugins import slurm_observations

        with self.assertRaisesRegex(ValueError, "nonempty"):
            slurm_observations({"job_id": "42", "observations": []})
        with self.assertRaisesRegex(ValueError, "JobID"):
            slurm_observations({"job_id": "42", "observations": [
                {"observed_at": "2026-12-01T00:00:00Z", "records": [{"State": "COMPLETED"}]},
            ]})


if __name__ == "__main__":
    unittest.main()
