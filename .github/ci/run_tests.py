"""Run source tests with explicit expectations for Docker skips."""

import argparse
import os
from pathlib import Path
import sys
import unittest


ROOT = Path(__file__).resolve().parents[2]
DOCKER_PATTERNS = ("test_experiment_runner.py", "test_tool_*.py")
DOCKER_TESTS = {
    "test_experiment_runner.LiveDockerTests.test_live_docker_scores_workflow_after_approval",
    "test_experiment_runner.LiveDockerTests.test_live_docker_removes_running_container_after_timeout",
    "test_experiment_runner.LiveDockerTests.test_live_docker_runs_candidate_and_scorer_in_separate_isolated_containers",
    "test_tool_factory_live.LiveToolFactoryTests.test_qualified_periodic_tool_becomes_callable_after_review",
    "test_tool_factory_live.LiveToolFactoryTests.test_schema_valid_wrong_holdout_label_blocks_publication",
}
DOCKER_SKIP_REASON = "no local Docker test image requested"


class TestResult(unittest.TextTestResult):
    def __init__(self, stream, descriptions, verbosity):
        super().__init__(stream, descriptions, verbosity)
        self.passed = set()

    def addSuccess(self, test):
        super().addSuccess(test)
        self.passed.add(test.id())


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=("offline", "docker"))
    args = parser.parse_args()
    docker = args.mode == "docker"
    if docker != bool(os.environ.get("PHYAOS_DOCKER_TEST_IMAGE")):
        parser.error("PHYAOS_DOCKER_TEST_IMAGE must be set only in docker mode")

    loader = unittest.TestLoader()
    patterns = DOCKER_PATTERNS if docker else ("test_*.py",)
    suite = unittest.TestSuite(
        loader.discover(str(ROOT / "tests"), pattern=pattern) for pattern in patterns
    )
    result = unittest.TextTestRunner(verbosity=2, resultclass=TestResult).run(suite)
    if docker:
        missing = DOCKER_TESTS - result.passed
        for test in sorted(missing):
            print(f"Missing successful live Docker test: {test}", file=sys.stderr)
        return 0 if result.wasSuccessful() and not result.skipped and not missing else 1
    expected_skips = {(name, DOCKER_SKIP_REASON) for name in DOCKER_TESTS}
    actual_skips = {(test.id(), reason) for test, reason in result.skipped}
    if actual_skips != expected_skips:
        for test, reason in sorted(actual_skips - expected_skips):
            print(f"Unexpected skip: {test} ({reason})", file=sys.stderr)
        for test, _ in sorted(expected_skips - actual_skips):
            print(f"Missing expected Docker skip: {test}", file=sys.stderr)
        return 1
    return int(not result.wasSuccessful() or result.testsRun == 0)


if __name__ == "__main__":
    raise SystemExit(main())
