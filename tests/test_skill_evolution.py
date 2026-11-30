import importlib.util
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from phyaos.skill_evolution import SkillEvolution, publish_lock
from phyaos.runtime import write_json as store_json


START = "---\nname: vasp-convergence\ndescription: Interpret VASP convergence.\n---\n\n"
BASELINE = START + "Check the electronic convergence in OUTCAR.\n"
IMPROVED = BASELINE + "Check the ionic convergence separately before accepting a relaxation.\n"
EVALUATOR = """\
import json, sys
payload = json.load(sys.stdin)
skill = payload["skill"]
json.dump({"passes": {case["id"]: case["requires"] in skill for case in payload["cases"]}},
          sys.stdout)
"""


@unittest.skipUnless(importlib.util.find_spec("yaml"), "install the skills extra")
class SkillEvolutionTests(unittest.TestCase):
    def setUp(self):
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.skill = self.root / "vasp-convergence"
        self.skill.mkdir()
        self.target = self.skill / "SKILL.md"
        self.target.write_text(BASELINE, encoding="utf-8", newline="")
        self.evolution = SkillEvolution(self.root / "state")
        self.evaluator = self.root / "evaluate.py"
        self.evaluator.write_text(EVALUATOR, encoding="utf-8")
        self.train = [{"id": "ionic", "requires": "ionic convergence separately"}]
        self.holdout = [{"id": "electronic-holdout", "requires": "electronic convergence"}]
        self.evidence = "An earlier run accepted electronic convergence as evidence of a relaxed structure."

    def propose(self, content):
        failure = self.evolution.capture("vasp-convergence", self.evidence)
        agent = self.root / "fake_agent.py"
        agent.write_text(
            "import json, pathlib, sys\n"
            "prompt = sys.stdin.buffer.read().decode('utf-8')\n"
            "assert 'accepted electronic convergence' in prompt and 'electronic-holdout' not in prompt\n"
            f"pathlib.Path('SKILL.md').write_text({content!r}, encoding='utf-8', newline='')\n"
            "print(json.dumps({'type':'result','subtype':'success','result':'Separate the convergence tests.'}))\n",
            encoding="utf-8",
        )
        with patch("phyaos.runtime.resolve_command", return_value=[sys.executable, str(agent)]):
            return self.evolution.propose(self.skill, (failure["case_id"],), "claude", 30)

    def evaluate(self, draft):
        return self.evolution.evaluate(draft["draft_id"], self.evaluator, self.train, self.holdout, 40)

    def test_a_passing_draft_only_replaces_the_skill_after_review(self):
        first = self.evolution.capture("vasp-convergence", self.evidence)
        self.assertEqual(first, self.evolution.capture("vasp-convergence", self.evidence))
        draft = self.propose(IMPROVED)
        evaluation = self.evaluate(draft)
        self.assertEqual(evaluation["status"], "qualified")
        self.assertEqual(evaluation["train"]["improved"], ["ionic"])
        self.assertEqual(self.target.read_text(encoding="utf-8"), BASELINE)
        receipt = self.evolution.publish(evaluation["evaluation_id"], "fixture reviewer")
        self.assertEqual(receipt["status"], "published")
        self.assertEqual(receipt["reviewed_by"], "fixture reviewer")
        self.assertEqual(self.target.read_text(encoding="utf-8"), IMPROVED)
        self.assertEqual(self.evolution.publish(evaluation["evaluation_id"], "fixture reviewer"), receipt)

    def test_training_improvement_cannot_hide_a_holdout_regression(self):
        alternative = START + "Check the ionic convergence separately.\n"
        evaluation = self.evaluate(self.propose(alternative))
        self.assertEqual(evaluation["status"], "rejected")
        self.assertEqual(evaluation["holdout"]["regressed"], ["electronic-holdout"])
        with self.assertRaisesRegex(ValueError, "qualified"):
            self.evolution.publish(evaluation["evaluation_id"], "fixture reviewer")
        self.assertEqual(self.target.read_text(encoding="utf-8"), BASELINE)

    def test_publish_preserves_external_edits_to_the_baseline(self):
        evaluation = self.evaluate(self.propose(IMPROVED))
        edited = BASELINE + "Another author added a note.\n"
        self.target.write_text(edited, encoding="utf-8", newline="")
        with self.assertRaisesRegex(ValueError, "changed"):
            self.evolution.publish(evaluation["evaluation_id"], "fixture reviewer")
        self.assertEqual(self.target.read_text(encoding="utf-8"), edited)

    def test_required_holdout_case_blocks_a_gap_even_when_already_missing_in_baseline(self):
        self.holdout.append({"id": "md", "requires": "Skip the ionic criterion for molecular dynamics.",
                             "required": True})
        evaluation = self.evaluate(self.propose(IMPROVED))
        self.assertEqual(evaluation["status"], "rejected")
        self.assertEqual(evaluation["holdout"]["failed_required"], ["md"])
        self.assertEqual(evaluation["holdout"]["regressed"], [])

    def test_later_rejection_supersedes_a_passing_receipt_for_the_same_draft(self):
        draft = self.propose(IMPROVED)
        original = self.evaluate(draft)
        self.assertEqual(original["status"], "qualified")

        self.holdout.append({"id": "new_required", "requires": "Check molecular dynamics separately.",
                             "required": True})
        rejected = self.evaluate(draft)
        self.assertEqual(rejected["status"], "rejected")

        with self.assertRaisesRegex(ValueError, "latest completed evaluation"):
            self.evolution.publish(original["evaluation_id"], "fixture reviewer")
        self.assertEqual(self.target.read_text(encoding="utf-8"), BASELINE)

    def test_publication_uses_the_same_lock_as_another_writer_of_the_target(self):
        evaluation = self.evaluate(self.propose(IMPROVED))
        with publish_lock(self.target):
            with self.assertRaisesRegex(OSError, "another process"):
                self.evolution.publish(evaluation["evaluation_id"], "fixture reviewer")
        self.assertEqual(self.target.read_text(encoding="utf-8"), BASELINE)

    def test_release_can_complete_after_skill_replace_before_receipt_write(self):
        evaluation = self.evaluate(self.propose(IMPROVED))
        key = evaluation["evaluation_id"]
        receipt_path = self.evolution.root / "releases" / f"{key}.json"

        def fail_final_receipt(path, payload):
            if payload["status"] == "published":
                raise OSError("test interruption before final receipt")
            store_json(path, payload)

        with patch("phyaos.skill_evolution.write_json", side_effect=fail_final_receipt):
            with self.assertRaisesRegex(OSError, "test interruption"):
                self.evolution.publish(key, "fixture reviewer")
        pending = json.loads(receipt_path.read_text(encoding="utf-8"))
        self.assertEqual(pending["status"], "pending")
        self.assertEqual(self.target.read_text(encoding="utf-8"), IMPROVED)
        with patch("phyaos.skill_evolution.replace_skill") as replace:
            published = self.evolution.publish(key, "fixture reviewer")
        replace.assert_not_called()
        self.assertEqual(published["reviewed_at"], pending["reviewed_at"])
        self.assertEqual(published["status"], "published")

    def test_duplicate_judgments_fail_evaluation(self):
        self.evaluator.write_text("print('{\"passes\":{\"ionic\":false,\"ionic\":true}}')\n", encoding="utf-8")
        result = self.evaluate(self.propose(IMPROVED))
        self.assertEqual(result["status"], "failed")
        self.assertIn("Duplicate JSON key", result["error"])
