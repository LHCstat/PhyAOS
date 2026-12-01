from hashlib import sha256
import importlib.util
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest


POSCAR = """Synthetic positions
1.0
8 0 0
0 8 0
0 0 8
Ni O
2 2
Direct
0.125 0.125 0.125
0.375 0.125 0.125
0.250 0.125 0.125
0.125 0.250 0.125
"""
INCAR = "SYSTEM = fixture; NSW = 0; EDIFF = 1E-5\nENCUT = 520 ! eV\n"
KPOINTS = "Synthetic mesh\n0\nGamma\n2 2 2\n0 0 0\n"
OSZICAR = """       N       E                     dE             d eps       ncg     rms
DAV:   1    -.1201E+02       -.1201E+02       -.1000E-01    16    .1E+00
DAV:   2    -.1202E+02       -.1000E-06       -.1000E-06    16    .1E-06
   1 F= -.1202E+02 E0= -.1203E+02  d E =-.1202E+02  mag= 2.0
"""
OUTCAR = """ free  energy   TOTEN  =       -12.020000 eV
 energy without entropy = -12.035 energy(sigma->0) = -12.030000
 magnetization (x)
 # of ion       s       p       d       tot
 ------------------------------------------
    1          0.0     0.0     1.1     1.1
    2          0.0     0.0     0.7     0.7
    3          0.0     0.0     0.1     0.1
    4          0.0     0.0     0.1     0.1
 ------------------------------------------
 tot           0.0     0.0     2.0     2.0
 General timing and accounting informations for this job:
"""
WANNIER_HR = """Synthetic Hamiltonian
2
1
1
0 0 0 1 1 1.5000 0.0000
0 0 0 2 1 0.3000 0.4000
0 0 0 1 2 0.3000 -0.4000
0 0 0 2 2 0.5000 0.0000
"""


@unittest.skipUnless(importlib.util.find_spec("ase"), "install the research extra")
class MaterialsImportTests(unittest.TestCase):
    def setUp(self):
        self.temporary = TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        self.manifest = {
            "schema_version": 1,
            "source": {"id": "synthetic", "revision": "v1", "classification": "synthetic"},
            "study": {"target_reference": "Synthetic total energy per cell", "energy_kind": "sigma_zero", "geometry_stage": "initial"},
            "samples": [self.sample(index) for index in range(3)],
        }

    def sample(self, index):
        prefix = f"run{index}"
        directory = self.root / prefix
        directory.mkdir()
        artifacts = {}
        for kind, contents in {"poscar": POSCAR, "incar": INCAR, "kpoints": KPOINTS, "oszicar": OSZICAR,
                               "outcar": OUTCAR, "wannier_hr": WANNIER_HR}.items():
            file = directory / kind.upper()
            contents = contents.replace("0.375 0.125 0.125", f"{0.375 + index * 0.015} 0.125 0.125")
            file.write_bytes(contents.encode("utf-8"))
            artifacts[kind] = {"path": f"{prefix}/{file.name}"}
        return {
            "id": prefix, "group": f"family{index}", "split": "holdout" if index == 2 else "train",
            "artifacts": artifacts,
            "structure": {"parent_id": "mother-phase", "supercell_matrix": [[2, 0, 0], [0, 2, 0], [0, 0, 1]],
                          "strain": [[0, 0, 0], [0, 0, 0], [0, 0, 0]], "equivalence_id": f"equivalent-{index}",
                          "vacancies_fractional": [[0.25, 0.25, 0.125], [0.50, 0.125, 0.125]]},
            "protocol": {"vasp_version": "synthetic", "functional": "PBE", "potentials": {"Ni": "Ni fixture", "O": "O fixture"}},
        }

    def load(self):
        from phyaos.materials_import import import_materials

        return import_materials(self.manifest, self.root)

    def test_only_final_scf_deltas_determine_electronic_convergence(self):
        from phyaos.materials_vasp import assess_convergence, parse_incar, parse_oszicar

        early_overflow = OSZICAR.replace("-.1000E-01", "-.1000E+350")
        parsed = parse_oszicar(early_overflow)
        self.assertEqual(assess_convergence(parse_incar(INCAR), parsed, {}, 4)["electronic"], "pass")
        final_overflow = early_overflow.replace("-.1000E-06", "-.1000E+350")
        parsed = parse_oszicar(final_overflow)
        self.assertEqual(parsed["steps"][0]["sigma_zero"], -12.03)
        self.assertEqual(assess_convergence(parse_incar(INCAR), parsed, {}, 4)["electronic"], "unknown")

    def test_incomplete_ionic_summary_cannot_confirm_oszicar_only_run(self):
        from phyaos.materials_vasp import assess_convergence, parse_incar, parse_oszicar

        for truncated in ("  2 F= -12.99\n", "  2 F= ******** E0= -12.99\n"):
            with self.subTest(summary=truncated):
                parsed = parse_oszicar(OSZICAR + truncated)
                self.assertFalse(parsed["complete_steps_only"])
                self.assertEqual(assess_convergence(parse_incar(INCAR), parsed, {}, 4)["electronic"], "unknown")

    def test_provenance_extracts_energy_kinds_and_only_qualified_discovery_dataset(self):
        report = self.load()
        self.assertEqual(report["status"], "dataset_ready")
        self.assertEqual(report["source"]["classification"], "synthetic")
        self.assertEqual(len(report["manifest_sha256"]), 64)
        first = report["samples"][0]
        self.assertEqual(first["artifacts"]["oszicar"]["sha256"], sha256(OSZICAR.encode()).hexdigest())
        self.assertEqual(first["observations"]["energies_ev"], {"free": -12.02, "sigma_zero": -12.03, "without_entropy": -12.035})
        self.assertEqual(first["observations"]["magnetic_moments_mu_b"], {"x": [1.1, 0.7, 0.1, 0.1]})
        self.assertEqual(first["observations"]["wannier_hr"]["num_wann"], 2)
        self.assertEqual(first["observations"]["convergence"]["electronic"], "pass")
        self.assertEqual(report["dataset"]["feature_phase"], "initial")
        self.assertEqual(report["dataset"]["samples"][0]["feature_phase"], "initial")
        self.assertEqual(report["dataset"]["samples"][0]["configuration_orbit"], "equivalent-0")
        self.assertEqual(report["dataset"]["samples"][0]["energy_ev"], -12.03)
        self.assertEqual(report["dataset"]["samples"][0]["structure"]["sites"][0]["element"], "Ni")
        from phyaos.physics_discovery import discover

        fit, _ = discover(report["dataset"], max_terms=0)
        self.assertEqual(fit["holdout"]["groups"], ["family2"])

    def test_truncated_or_conflicting_observations_are_not_fit(self):
        (self.root / "run0/OUTCAR").write_text(OUTCAR.replace("-12.030000", "-15.030000"), encoding="utf-8")
        (self.root / "run1/OSZICAR").write_text(OSZICAR + "DAV: 1 -11.3 -0.04 -0.04 32 .1\n", encoding="utf-8")
        (self.root / "run1/OUTCAR").unlink()
        report = self.load()
        self.assertEqual(report["status"], "dataset_blocked")
        self.assertIn("energy_conflict:sigma_zero", report["samples"][0]["issues"])
        self.assertEqual(report["samples"][1]["observations"]["convergence"]["electronic"], "unknown")
        self.assertEqual(report["samples"][1]["artifacts"]["outcar"]["status"], "missing")
        self.assertIsNone(report["dataset"])

    def test_split_and_protocol_checks(self):
        holdout = self.manifest["samples"][2]
        holdout["structure"]["equivalence_id"] = "equivalent-0"
        self.assertIn("equivalent_configurations_cross_split", self.load()["issues"])
        holdout["structure"]["equivalence_id"] = "equivalent-2"
        holdout["protocol"]["functional"] = "PBEsol"
        self.assertIn("incompatible_source_protocols", self.load()["issues"])
        holdout["protocol"]["functional"] = "PBE"
        holdout["structure"]["strain"][0][0] = 0.02
        self.assertIn("incompatible_source_protocols", self.load()["issues"])

    def test_rejects_path_escape_and_excludes_mismatched_hash(self):
        outcar = self.manifest["samples"][0]["artifacts"]["outcar"]
        outcar["sha256"] = "0" * 64
        report = self.load()
        self.assertEqual(report["samples"][0]["artifacts"]["outcar"]["status"], "hash_mismatch")
        self.assertEqual(report["status"], "dataset_blocked")
        outcar["path"] = "../elsewhere"
        with self.assertRaisesRegex(ValueError, "relative artifact path"):
            self.load()

    def test_wannier_matrix_audit_quarantines_bad_optional_evidence(self):
        (self.root / "run0/WANNIER_HR").write_text(WANNIER_HR.replace("0.3000 -0.4000", "0.3000 0.4000"), encoding="utf-8")
        report = self.load()
        self.assertEqual(report["samples"][0]["observations"]["wannier_hr"]["status"], "invalid")
        self.assertEqual(report["status"], "dataset_ready")

    def test_csv_target_is_mapped_by_id_and_cross_checked(self):
        item = self.manifest["samples"][0]
        item["artifacts"]["energy_table"] = {"path": "energy.csv"}
        item["energy_table_row"] = {"id_column": "sample", "id": "run0", "energy_column": "E", "unit": "eV/cell",
                                    "energy_kind": "sigma_zero"}
        file = self.root / "energy.csv"
        file.write_text("sample,E\nother,-90\nrun0,-12.03\n", encoding="utf-8")
        result = self.load()["samples"][0]
        self.assertEqual(result["observations"]["energy_sources_ev"]["energy_table"], {"sigma_zero": -12.03})
        file.write_text("sample,E\nrun0,-30\n", encoding="utf-8")
        self.assertIn("energy_conflict:sigma_zero", self.load()["samples"][0]["issues"])

    def test_relaxation_requires_final_forces_in_addition_to_stop_marker(self):
        for sample in self.manifest["samples"]:
            artifact = sample["artifacts"]
            artifact["contcar"] = {"path": f"{sample['id']}/CONTCAR"}
            original = self.root / artifact["poscar"]["path"]
            (self.root / artifact["contcar"]["path"]).write_bytes(original.read_bytes())
            sample["structure"]["relaxed_vacancies_fractional"] = sample["structure"]["vacancies_fractional"]
            (self.root / artifact["incar"]["path"]).write_text(INCAR.replace("NSW = 0", "NSW = 4; IBRION = 2; EDIFFG = -0.01"), encoding="utf-8")
        self.manifest["study"]["geometry_stage"] = "relaxed"
        footer = " General timing and accounting informations for this job:"
        stop = " reached required accuracy - stopping structural energy minimisation\n"
        text = OUTCAR.replace(footer, stop + footer)
        for sample in self.manifest["samples"]:
            (self.root / sample["artifacts"]["outcar"]["path"]).write_text(text, encoding="utf-8")
        self.assertEqual(self.load()["samples"][0]["observations"]["convergence"]["ionic"], "unknown")
        force = " POSITION                                       TOTAL-FORCE (eV/Angst)\n -------------------\n"
        force += " 1 2 3 .003 .004 0.0\n" * 4 + " -------------------\n"
        for sample in self.manifest["samples"]:
            (self.root / sample["artifacts"]["outcar"]["path"]).write_text(text.replace(stop, force + stop), encoding="utf-8")
        report = self.load()
        self.assertEqual(report["status"], "dataset_ready")
        self.assertAlmostEqual(report["samples"][0]["observations"]["convergence"]["max_force_ev_per_angstrom"], .005)
        (self.root / "run0/OUTCAR").write_text(text.replace(stop, force.replace(".003", ".02") + stop), encoding="utf-8")
        self.assertEqual(self.load()["samples"][0]["observations"]["convergence"]["ionic"], "fail")

    def test_incar_and_effective_outcar_parameter_conflict(self):
        (self.root / "run0/OUTCAR").write_text(" NSW = 100 ionic steps\n" + OUTCAR, encoding="utf-8")
        self.assertIn("effective_incar_conflict:NSW", self.load()["samples"][0]["issues"])

    def test_outcar_footer_cannot_seal_later_energy_or_duplicate_runs(self):
        self.manifest["study"]["energy_kind"] = "without_entropy"
        file = self.root / "run0/OUTCAR"
        accounting = " ========================================================\n"
        accounting += "   Total CPU time used (sec): 12.7\n   Voluntary context switches: 3\n"
        file.write_text(OUTCAR + accounting, encoding="utf-8")
        self.assertEqual(self.load()["samples"][0]["status"], "qualified")
        later_run = " free energy TOTEN = -12.020000 eV\n energy without entropy = -12.910 energy(sigma->0) = -12.030000\n"
        for tail in (later_run, later_run + OUTCAR):
            with self.subTest(tail=tail):
                file.write_text(OUTCAR + accounting + tail, encoding="utf-8")
                report = self.load()
                first = report["samples"][0]
                self.assertIn("outcar_end_of_run_unverified", first["issues"])
                self.assertNotIn("without_entropy", first["observations"]["energies_ev"])
                self.assertIsNone(report["dataset"])

    def test_missing_declared_output_differs_from_deliberate_oszicar_only_static_run(self):
        (self.root / "run0/OUTCAR").unlink()
        result = self.load()["samples"][0]
        self.assertIn("declared_artifact_missing:outcar", result["issues"])
        self.assertEqual(result["status"], "excluded")
        del self.manifest["samples"][0]["artifacts"]["outcar"]
        report = self.load()
        self.assertEqual(report["status"], "dataset_ready")
        convergence = report["samples"][0]["observations"]["convergence"]
        self.assertEqual(convergence["completion_evidence"], "static_oszicar_summary")

    def test_comparison_accepts_consistent_parent_lattice_with_different_supercell_basis(self):
        holdout = self.manifest["samples"][2]
        holdout["structure"]["supercell_matrix"] = [[2, 2, 0], [0, 2, 0], [0, 0, 1]]
        vacancies = holdout["structure"]["vacancies_fractional"]
        holdout["structure"]["vacancies_fractional"] = [[x, y - x, z] for x, y, z in vacancies]
        file = self.root / "run2/POSCAR"
        lines = file.read_text(encoding="utf-8").splitlines()
        lines[2] = "8.00000001 8 0"
        for index in range(8, 12):
            x, y, z = map(float, lines[index].split())
            lines[index] = f"{x} {y - x} {z}"
        file.write_text("\n".join(lines) + "\n", encoding="utf-8")
        observed = self.load()
        self.assertEqual(observed["status"], "dataset_ready")
        self.assertAlmostEqual(observed["samples"][2]["observations"]["inferred_parent_cell_angstrom"][0][0], 4.0)
        lines[2] = "8.1 8 0"
        file.write_text("\n".join(lines) + "\n", encoding="utf-8")
        self.assertIn("inconsistent_inferred_parent_lattices", self.load()["issues"])

    def test_cli_writes_dataset_only_when_explicitly_requested(self):
        manifest_path = self.root / "manifest.json"
        manifest_path.write_text(json.dumps(self.manifest), encoding="utf-8")
        command = [sys.executable, "-B", "-m", "phyaos", "materials-import", str(manifest_path), "--root", str(self.root)]
        full = subprocess.run(command, text=True, check=True, capture_output=True, timeout=30)
        self.assertEqual(json.loads(full.stdout)["status"], "dataset_ready")
        dataset = subprocess.run([*command, "--dataset"], text=True, check=True, capture_output=True, timeout=30)
        self.assertEqual(len(json.loads(dataset.stdout)["samples"]), 3)


if __name__ == "__main__":
    unittest.main()
