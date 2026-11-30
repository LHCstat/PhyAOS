import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
from threading import Event
import unittest
from unittest.mock import patch

from phyaos.autoresearch import Budget, Lab, LabConfig, execute_batch, record_commit
from phyaos.runtime import git as runtime_git


EXPERIMENT = 'import json, sys\nprint(json.dumps([{} for x in json.load(sys.stdin)]))\n'
EVALUATOR = """\
import json, sys
evaluation = json.load(sys.stdin)
assert evaluation["elapsed_seconds"] > 0
expected = [x ** 2 for x in evaluation["cases"]]
predictions = evaluation["predictions"]
assert len(predictions) == len(expected)
error = sum(abs(a - b) for a, b in zip(predictions, expected))
print(json.dumps({"score": error, "metrics": {"cases": len(expected)}}))
"""


class AutoResearchTests(unittest.TestCase):
    def setUp(self):
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.repo = self.root / "source"
        self.repo.mkdir()
        self.git("init", "-q")
        self.baseline = EXPERIMENT.format("0")
        (self.repo / "experiment.py").write_text(self.baseline, encoding="utf-8")
        self.git("add", "experiment.py")
        self.git("-c", "user.name=Fixture", "-c", "user.email=test@example.invalid",
                 "commit", "-qm", "fixture")
        self.evaluator = self.root / "evaluate.py"
        self.evaluator.write_text(EVALUATOR, encoding="utf-8")
        self.state = self.root / "lab"

    def git(self, *arguments):
        return subprocess.check_output(
            ["git", "-C", str(self.repo), *arguments], stderr=subprocess.PIPE, text=True
        ).strip()

    def proposal(self, name, code, feedback=None):
        script = self.root / f"{name}.py"
        feedback_check = f"assert {feedback!r} in prompt\n" if feedback else ""
        script.write_text(
            "import json, pathlib, sys\n"
            "assert not pathlib.Path('evaluate.py').exists()\n"
            "prompt = sys.stdin.buffer.read().decode('utf-8')\n"
            "assert '391' not in prompt\n"
            f"{feedback_check}"
            f"pathlib.Path('experiment.py').write_text({code!r}, encoding='utf-8')\n"
            "pathlib.Path('evaluate.py').write_text('raise RuntimeError()')\n"
            "print(json.dumps({'type':'result','subtype':'success','result':'changed'}))\n",
            encoding="utf-8",
        )
        return [sys.executable, str(script)]

    def optimize(self, *proposals, **settings):
        config = LabConfig(
            repo=self.repo, evaluator=self.evaluator, backend="claude", iterations=len(proposals),
            direction="min", budget_seconds=60, step_timeout_seconds=10, **settings,
        )
        with patch("phyaos.runtime.resolve_command", side_effect=proposals):
            return Lab(self.state).optimize(config, "Improve the square approximation.", [1, 2], [391])

    def test_accepts_improvement_and_rejects_regression_without_modifying_source(self):
        source_head = self.git("rev-parse", "HEAD")
        improved = EXPERIMENT.format("x ** 2")
        report = self.optimize(
            self.proposal("better", improved),
            self.proposal("worse", EXPERIMENT.format("20"), '"decision": "accepted", "score": 0'),
        )
        self.assertEqual(report["status"], "completed")
        self.assertEqual(report["baseline"]["score"], 5)
        self.assertEqual(report["selected"]["score"], 0, report)
        self.assertEqual([item["decision"] for item in report["attempts"]], ["accepted", "rejected"])
        self.assertEqual(report["holdout"]["selected"]["score"], 0)
        self.assertEqual(self.git("rev-parse", "HEAD"), source_head)
        self.assertEqual((self.repo / "experiment.py").read_text(), self.baseline)
        lab_directory = self.state / "labs" / report["lab_id"]
        self.assertEqual((lab_directory / "best_experiment.py").read_text(), improved)
        self.assertEqual(json.loads((lab_directory / "report.json").read_text()), report)

    def test_keeps_last_accepted_version_after_a_broken_trial(self):
        report = self.optimize(self.proposal("broken", "raise RuntimeError('fixture')\n"))
        self.assertEqual(report["status"], "completed")
        self.assertEqual(report["attempts"][0]["decision"], "evaluation_failed")
        self.assertEqual(report["selected"]["commit"], report["baseline"]["commit"])

    def test_holdout_exposes_a_candidate_that_only_improves_training_cases(self):
        biased = EXPERIMENT.format("x ** 2 if x < 5 else 10 ** 8")
        report = self.optimize(self.proposal("biased", biased))
        self.assertEqual(report["attempts"][0]["decision"], "accepted")
        self.assertTrue(report["holdout"]["regressed"])
        self.assertEqual(report["selected"]["commit"], report["baseline"]["commit"])

    def test_holdout_execution_failure_restores_the_valid_baseline(self):
        broken = EXPERIMENT.format("x ** 2 if x < 5 else 1 / 0")
        report = self.optimize(self.proposal("broken_holdout", broken))
        self.assertEqual(report["status"], "completed")
        self.assertEqual(report["attempts"][0]["decision"], "accepted")
        self.assertIsNotNone(report["holdout"]["candidate_error"])
        self.assertEqual(report["selected"]["commit"], report["baseline"]["commit"])
        lab_directory = self.state / "labs" / report["lab_id"]
        self.assertEqual((lab_directory / "best_experiment.py").read_text(), self.baseline)

    def test_missing_backend_is_reported_without_claiming_the_optimization_completed(self):
        report = self.optimize(None)
        self.assertEqual(report["status"], "unavailable")
        self.assertEqual(report["attempts"][0]["agent_status"], "unavailable")
        self.assertIsNone(report["holdout"])

    def test_accepted_git_blob_is_identical_to_the_scored_bytes(self):
        attributes = self.root / "git-attributes"
        attributes.write_text("experiment.py text\n", encoding="utf-8")
        self.git("config", "core.attributesfile", str(attributes))
        source = b"print('scored bytes')\r\n"
        commit = record_commit(self.repo, source, "accepted", parent=self.git("rev-parse", "HEAD"))
        stored = subprocess.check_output(
            ["git", "-C", str(self.repo), "cat-file", "blob", f"{commit}:experiment.py"]
        )
        self.assertEqual(stored, source)

    def test_committed_winner_is_reconciled_when_the_ref_update_client_times_out(self):
        parent = self.git("rev-parse", "HEAD")

        def uncertain_git(repo, *arguments, deadline=None):
            value = runtime_git(repo, *arguments, deadline=deadline)
            if "update-ref" in arguments:
                raise subprocess.TimeoutExpired(list(arguments), 1)
            return value

        with patch("phyaos.autoresearch.git", side_effect=uncertain_git):
            winner = record_commit(self.repo, b"print('winner')\n", "accepted", parent=parent)
        self.assertEqual(winner, self.git("rev-parse", "HEAD"))
        self.assertEqual(self.git("rev-parse", "HEAD^"), parent)

    def test_parallel_trials_share_a_baseline_and_commit_only_the_best(self):
        script = self.root / "two_workers.py"
        script.write_text(
            "import json, pathlib, re, sys, time\n"
            "prompt = sys.stdin.buffer.read().decode('utf-8')\n"
            "number = int(re.search(r'Candidate (\\d+) of 2', prompt)[1])\n"
            "markers = pathlib.Path(sys.argv[1])\n"
            "(markers / f'active-{number}').touch()\n"
            "deadline = time.monotonic() + 5\n"
            "while not (markers / f'active-{3 - number}').exists():\n"
            "    if time.monotonic() >= deadline:\n"
            "        raise RuntimeError('other trial did not run concurrently')\n"
            "    time.sleep(0.03)\n"
            f"program = {EXPERIMENT!r}\n"
            "pathlib.Path('experiment.py').write_text(program.format('x ** 2' if number == 2"
            " else 'x ** 2 + 1'), encoding='utf-8')\n"
            "print(json.dumps({'type':'result','subtype':'success','result':'changed'}))\n",
            encoding="utf-8",
        )
        command = [sys.executable, str(script), str(self.root)]
        report = self.optimize(command, command, jobs=2)
        self.assertEqual(report["status"], "completed", report)
        self.assertEqual([item["decision"] for item in report["attempts"]], ["superseded", "accepted"])
        self.assertEqual({item["base_commit"] for item in report["attempts"]}, {report["baseline"]["commit"]})
        self.assertEqual(report["selected"]["score"], 0)
        latest = Path(report["directory"]) / "versions"
        count = subprocess.check_output(
            ["git", "-C", str(latest), "rev-list", "--count", "HEAD"], text=True
        ).strip()
        self.assertEqual(count, "2")

    def test_parallel_worker_error_cancels_an_earlier_active_worker(self):
        config = LabConfig(self.repo, self.evaluator, "claude", iterations=2, jobs=2)
        budget = Budget(config)
        active = Event()
        completed = {}

        def trial(number):
            if number == 1:
                active.set()
                if not budget.cancel.wait(2):
                    raise TimeoutError("first worker did not receive cancellation")
                return "stopped"
            if not active.wait(2):
                raise TimeoutError("first worker never started")
            raise OSError("worker health check failed")

        with self.assertRaisesRegex(OSError, "worker health check failed"):
            execute_batch(range(1, 3), trial, budget, completed)
        self.assertEqual(completed, {1: "stopped"})

    def test_metric_guard_rejects_training_regression_despite_a_better_score(self):
        from phyaos.autoresearch import MetricGuard

        self.evaluator.write_text(
            EVALUATOR.replace('"cases": len(expected)', '"peak": max(predictions)'), encoding="utf-8"
        )
        report = self.optimize(
            self.proposal("more_accurate", EXPERIMENT.format("x ** 2")),
            guards=(MetricGuard("peak", "min"),),
        )
        attempt = report["attempts"][0]
        self.assertEqual(attempt["candidate"]["score"], 0)
        self.assertEqual(attempt["decision"], "rejected")
        self.assertEqual(attempt["guard_violations"], ["peak"])
        self.assertEqual(report["selected"]["commit"], report["baseline"]["commit"])

    def test_metric_guard_is_also_checked_against_the_original_holdout(self):
        from phyaos.autoresearch import MetricGuard

        self.evaluator.write_text(
            EVALUATOR.replace('"cases": len(expected)', '"overshoots": sum(a > b for a, b in zip(predictions, expected))'),
            encoding="utf-8",
        )
        proposal = self.proposal("overshoot", EXPERIMENT.format("x ** 2 + (1 if x > 200 else 0)"))
        report = self.optimize(proposal, guards=(MetricGuard("overshoots", "min"),))
        self.assertEqual(report["attempts"][0]["decision"], "accepted")
        self.assertEqual(report["holdout"]["guard_violations"], ["overshoots"])
        self.assertEqual(report["selected"]["commit"], report["baseline"]["commit"])
