from contextlib import redirect_stdout
from importlib.util import find_spec
import io
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch


@unittest.skipUnless(find_spec("numpy") and find_spec("sympy"), "install the research extra")
class ReproductionTests(unittest.TestCase):
    def test_cli_reproduces_paper_and_checks_archive_integrity(self):
        from phyaos.__main__ import main
        from phyaos.science_reproduction import verify_reproduction

        with TemporaryDirectory() as temporary:
            output = io.StringIO()
            with redirect_stdout(output):
                status = main(["--state-dir", temporary, "reproduce", "fhs-2005"])
            self.assertEqual(status, 0, output.getvalue())
            outcome = json.loads(output.getvalue())
            self.assertEqual(outcome["execution"], "completed")
            self.assertEqual(outcome["qualification"], "qualified")
            directory = Path(outcome["directory"])
            checks = verify_reproduction(directory)
            self.assertEqual(checks["evidence_sha256"], outcome["evidence_sha256"])
            self.assertEqual(checks["qualification"], "qualified")
            publication = (directory / "report.md").read_text(encoding="utf-8")
            self.assertIn("3×9", publication)
            self.assertIn("9×27", publication)
            self.assertIn("https://arxiv.org/html/cond-mat/0503172v2", publication)
            result = json.loads((directory / "prediction.json").read_text(encoding="utf-8"))
            for case in result["cases"][:2]:
                self.assertAlmostEqual(case["raw_chern"][1], -2)
            math = json.loads((directory / "symbolic.json").read_text(encoding="utf-8"))
            self.assertEqual(math["status"], "pass")
            (directory / "prediction.json").write_text("{}", encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "Digest.*prediction"):
                verify_reproduction(directory)

    def test_execution_failure_is_preserved_without_qualification(self):
        from phyaos.experiment_runner import ExperimentError
        from phyaos.science_reproduction import reproduce, verify_reproduction

        with TemporaryDirectory() as temporary:
            with patch("phyaos.science_reproduction.run_program",
                       side_effect=ExperimentError("controlled numerical failure")):
                outcome = reproduce("fhs-2005", Path(temporary))
            self.assertEqual(outcome["execution"], "failed")
            self.assertEqual(outcome["qualification"], "pending")
            self.assertIn("controlled numerical failure", outcome["error"])
            self.assertEqual(verify_reproduction(Path(outcome["directory"]))["execution"], "failed")

    def test_resealed_complete_archive_requires_process_logs_and_consistent_evaluation(self):
        from phyaos.science_reproduction import reproduce, seal_archive, verify_reproduction

        with TemporaryDirectory() as temporary:
            outcome = reproduce("fhs-2005", Path(temporary))
            directory = Path(outcome["directory"])
            stderr = directory / "evaluator" / "stderr.log"
            original = stderr.read_bytes()
            stderr.unlink()
            seal_archive(directory, outcome["run_id"])
            with self.assertRaisesRegex(ValueError, "missing.*process logs"):
                verify_reproduction(directory)

            stderr.write_bytes(original)
            path = directory / "evaluation.json"
            evaluation = json.loads(path.read_text(encoding="utf-8"))
            evaluation["status"] = "rejected"
            content = json.dumps(evaluation)
            path.write_text(content, encoding="utf-8")
            (directory / "evaluator" / "stdout.log").write_text(content, encoding="utf-8")
            seal_archive(directory, outcome["run_id"])
            with self.assertRaisesRegex(ValueError, "Independent evaluator verdict disagrees"):
                verify_reproduction(directory)

    def test_agent_review_is_read_only_and_invalidated_by_evidence_change(self):
        from phyaos.runtime import git
        from phyaos.science_reproduction import reproduce, seal_archive, verify_reproduction

        def review(task):
            self.assertEqual(task.permission, "read-only")
            self.assertEqual(git(task.repo, "ls-tree", "--name-only", "HEAD"), "review-packet.json")
            packet = json.loads((task.repo / "review-packet.json").read_text(encoding="utf-8"))
            self.assertIn("prediction.json", packet["evidence"])
            self.assertIn("evaluation.json", packet["evidence"])
            response = json.dumps({
                "evidence_sha256": packet["evidence_sha256"],
                "decision": "approve", "findings": ["Both grids give the same middle-band Chern number."],
            })
            return SimpleNamespace(run_id="test-review", status="succeeded", response=response, error=None)

        with TemporaryDirectory() as temporary:
            with patch("phyaos.science_reproduction.Runtime.run", side_effect=review):
                outcome = reproduce("fhs-2005", Path(temporary), review_backend="claude")
            self.assertEqual(outcome["qualification"], "qualified", outcome)
            self.assertEqual(outcome["review"]["status"], "approve")
            directory = Path(outcome["directory"])
            self.assertEqual(verify_reproduction(directory)["qualification"], "qualified")
            outcome_path = directory / "outcome.json"
            original = outcome_path.read_bytes()
            without_review = json.loads(original)
            without_review["review"] = None
            outcome_path.write_text(json.dumps(without_review), encoding="utf-8")
            seal_archive(directory, outcome["run_id"])
            with self.assertRaisesRegex(ValueError, "Requested Agent review.*approval"):
                verify_reproduction(directory)
            outcome_path.write_bytes(original)
            prediction_path = directory / "prediction.json"
            prediction = json.loads(prediction_path.read_text(encoding="utf-8"))
            prediction["engine"]["numpy"] = "changed"
            prediction_path.write_text(json.dumps(prediction), encoding="utf-8")
            seal_archive(directory, outcome["run_id"])
            with self.assertRaisesRegex(ValueError, "Review receipt is stale"):
                verify_reproduction(directory)


if __name__ == "__main__":
    unittest.main()
