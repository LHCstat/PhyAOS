from contextlib import redirect_stdout
import io
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch


EXAMPLE = Path(__file__).resolve().parents[1] / "examples" / "hypothesis_arena" / "oxygen_vacancy.json"


def example():
    return json.loads(EXAMPLE.read_text(encoding="utf-8"))


class HypothesisArenaTests(unittest.TestCase):
    def test_synthetic_cli_ranks_measured_evidence_and_unmeasured_controls(self):
        from phyaos.__main__ import main

        stream = io.StringIO()
        with redirect_stdout(stream):
            result = main(["arena", str(EXAMPLE)])
        self.assertEqual(result, 0)
        report = json.loads(stream.getvalue())
        self.assertEqual(report["status"], "completed")
        self.assertEqual(report["evidence"]["hypotheses"]["elastic"]["status"], "falsified")
        self.assertNotIn("elastic", report["evidence"]["ranking"])
        self.assertEqual(len(report["duplicates"]), 1)
        self.assertEqual(len(report["lineage"]), 1)
        self.assertEqual(report["recommendations"][0]["experiment"], "fixed_geometry")
        self.assertNotIn("reference_pair", [row["experiment"] for row in report["recommendations"]])

    def test_reject_invalid_units_and_repeated_provenance(self):
        from phyaos.hypothesis_arena import run_arena

        source = example()
        source["observations"][0]["unit"] = "meV"
        with self.assertRaisesRegex(ValueError, "unit.*eV"):
            run_arena(source)
        source = example()
        repeated = dict(source["observations"][0], id="other-label")
        source["observations"].append(repeated)
        with self.assertRaisesRegex(ValueError, "Repeated observation source"):
            run_arena(source)

    def test_model_proposal_receives_the_preregistered_question_without_observations(self):
        from phyaos.hypothesis_arena import run_arena
        from phyaos.runtime import git

        data = example()
        new = dict(data["hypotheses"][0], id="new-test", mechanism="unpaired orbital mechanism",
                   claim="One orbital drives the measured response.")

        def fake_model(task, *, base_commit):
            self.assertEqual(task.permission, "read-only")
            self.assertEqual(git(task.repo, "ls-tree", "--name-only", base_commit), "brief.json")
            brief = (task.repo / "brief.json").read_text(encoding="utf-8")
            self.assertIn("expected_sigma", brief)
            self.assertNotIn("synthetic-reference-pair", brief)
            self.assertNotIn("synthetic_reference_1", brief)
            response = json.dumps({"schema_version": 1, "hypotheses": [new]})
            return SimpleNamespace(run_id="fixture", status="succeeded", response=response, error=None)

        with TemporaryDirectory() as temporary:
            with patch("phyaos.hypothesis_arena.Runtime.run", side_effect=fake_model):
                report = run_arena(data, state_dir=Path(temporary), propose_backend="claude")
        self.assertIn("new-test", report["hypotheses"])
        self.assertEqual(report["proposal"]["accepted_ids"], ["new-test"])

    def test_declared_id_collision_is_rejected_before_calling_proposal_backend(self):
        from phyaos.hypothesis_arena import run_arena

        data = example()
        data["combinations"][0]["id"] = data["hypotheses"][0]["id"]
        with TemporaryDirectory() as temporary:
            with patch("phyaos.hypothesis_arena.Runtime.run", side_effect=AssertionError("backend called")):
                with self.assertRaisesRegex(ValueError, "duplicate candidate ID"):
                    run_arena(data, state_dir=Path(temporary), propose_backend="claude")


if __name__ == "__main__":
    unittest.main()
