import importlib.util
import json
from pathlib import Path
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest

from phyaos.skill_evolution import validate_skill


LIBRARY = Path(__file__).resolve().parents[1] / "skills" / "materials"
SKILLS = {
    "vasp-input-review", "vasp-convergence", "vasp-error-recovery",
    "defect-formation-energy", "crystal-symmetry", "vacancy-enumeration",
    "wannier90-workflow", "tight-binding-analysis", "slurm-management",
    "cluster-expansion", "scientific-validation",
}


class MaterialsSkillTests(unittest.TestCase):
    def test_catalog_contains_each_planned_skill(self):
        present = {file.parent.name for file in LIBRARY.glob("*/SKILL.md")}
        self.assertEqual(present, SKILLS)

    @unittest.skipUnless(importlib.util.find_spec("yaml"), "install the skills extra")
    def test_metadata_and_documented_helper(self):
        for name in sorted(SKILLS):
            with self.subTest(skill=name):
                document = validate_skill((LIBRARY / name / "SKILL.md").read_bytes(), name)
                self.assertIn("scripts/check.py", document)
                self.assertIn("https://", document)

    def test_cases_run_from_individually_copied_skill_folders(self):
        with TemporaryDirectory() as temporary:
            root = Path(temporary)
            for name in sorted(SKILLS):
                with self.subTest(skill=name):
                    standalone = shutil.copytree(LIBRARY / name, root / name)
                    cases = json.loads((standalone / "cases.json").read_text(encoding="utf-8-sig"))
                    self.assertIsInstance(cases, list)
                    self.assertGreaterEqual(len(cases), 2)
                    labels = {case["name"] for case in cases}
                    self.assertEqual(len(labels), len(cases))
                    statuses = {case["expected"]["status"] for case in cases}
                    self.assertTrue(statuses <= {"pass", "fail", "unknown"})
                    self.assertGreaterEqual(len(statuses), 2)
                    for index, case in enumerate(cases):
                        with self.subTest(case=case["name"]):
                            test_file = root / f"{name}-{index}.json"
                            test_file.write_text(json.dumps(case["input"]), encoding="utf-8")
                            result = subprocess.run(
                                [sys.executable, "-I", "-X", "utf8", str(standalone / "scripts" / "check.py"),
                                 str(test_file)],
                                cwd=root, capture_output=True, text=True, encoding="utf-8", timeout=15,
                            )
                            self.assertEqual(result.returncode, 0, result.stderr)
                            actual = json.loads(result.stdout)
                            self.assertIsInstance(actual, dict)
                            for key, expected in case["expected"].items():
                                self.assertEqual(actual[key], expected, key)
