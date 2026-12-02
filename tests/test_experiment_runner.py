import json
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
from threading import Event
import unittest
from unittest.mock import patch

from phyaos.experiment_runner import DockerRunner, ExperimentError, MAX_OUTPUT_BYTES, run_program
from phyaos.runtime import execute


IMAGE_ID = "sha256:" + "0" * 64
PROGRAM = b"import json, sys; print(json.dumps({'input': json.load(sys.stdin)}))\n"


class DockerRunnerTests(unittest.TestCase):
    def setUp(self):
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.logs = Path(temporary.name) / "logs"

    def test_interactive_container_uses_pinned_image_and_no_host_mount(self):
        calls = []

        def docker(command, **kwargs):
            calls.append(command[1:])
            output = ""
            if command[1] == "image":
                output = json.dumps([{"Os": "linux", "Id": IMAGE_ID, "Config": {"Volumes": None}}])
            return subprocess.CompletedProcess(command, 0, stdout=output, stderr="")

        def attach(command, prompt, cwd, logs, timeout, *, cancel, output_limit):
            calls.append(command[1:])
            bootstrap = calls[1][-1]
            result = run_python([sys.executable, "-I", "-B", "-c", bootstrap], input=prompt, cwd=logs,
                                capture_output=True, text=True, check=True)
            (logs / "stdout.log").write_text(result.stdout, encoding="utf-8")
            return 0

        with (patch("phyaos.experiment_runner.find_on_path", return_value="docker.exe"),
              patch("phyaos.experiment_runner.subprocess.run", side_effect=docker),
              patch("phyaos.experiment_runner.execute", side_effect=attach)):
            runner = DockerRunner.resolve("user-image:tag", lambda: 5)
            value, _ = run_program(PROGRAM, "experiment.py", [1, "中文"], self.logs,
                                   lambda: 5, Event(), runner)
        self.assertEqual(value, {"input": [1, "中文"]})
        create, start, remove = calls[1:]
        self.assertIn(IMAGE_ID, create)
        self.assertNotIn("user-image:tag", create)
        self.assertIn("--network=none", create)
        self.assertIn("--pull=never", create)
        self.assertIn("--read-only", create)
        self.assertIn("--cap-drop=ALL", create)
        self.assertIn("--user=65534:65534", create)
        self.assertFalse(any(option.startswith(("--mount", "--volume", "-v")) for option in create))
        self.assertEqual(start[:4], ["container", "start", "--attach", "--interactive"])
        self.assertEqual(remove[:3], ["container", "rm", "--force"])
        self.assertEqual(remove[-1], start[-1])

    def test_image_resolution_accepts_empty_volumes_and_rejects_declared_volumes(self):
        with patch("phyaos.experiment_runner.find_on_path", return_value="docker.exe"):
            for config in ({}, {"Volumes": None}, {"Volumes": {}}):
                with self.subTest(config=config):
                    output = json.dumps([{"Os": "linux", "Id": IMAGE_ID, "Config": config}])
                    with patch("phyaos.experiment_runner.docker_control", return_value=
                               subprocess.CompletedProcess([], 0, output, "")):
                        self.assertEqual(DockerRunner.resolve("python:test", lambda: 5).image_id, IMAGE_ID)
            for config in (None, {"Volumes": {"/data": {}}}):
                with self.subTest(config=config):
                    output = json.dumps([{"Os": "linux", "Id": IMAGE_ID, "Config": config}])
                    with patch("phyaos.experiment_runner.docker_control", return_value=
                               subprocess.CompletedProcess([], 0, output, "")):
                        with self.assertRaisesRegex(OSError, "without declared volumes"):
                            DockerRunner.resolve("python:test", lambda: 5)

    def test_container_is_removed_when_attached_process_times_out(self):
        runner = DockerRunner("docker", IMAGE_ID)
        with (patch("phyaos.experiment_runner.subprocess.run") as command,
              patch("phyaos.experiment_runner.execute",
                    side_effect=subprocess.TimeoutExpired(["docker"], 0.5))):
            command.return_value = subprocess.CompletedProcess([], 0, "", "")
            with self.assertRaisesRegex(ExperimentError, "time limit"):
                run_program(PROGRAM, "experiment.py", [], self.logs, lambda: 5, Event(), runner)
        create, remove = (call.args[0] for call in command.call_args_list)
        self.assertEqual(remove[1:4], ["container", "rm", "--force"])
        self.assertIn(f"--name={remove[-1]}", create)

    def test_uncertain_creation_retries_removal_when_daemon_has_not_created_it_yet(self):
        runner = DockerRunner("docker", IMAGE_ID)
        missing = subprocess.CompletedProcess([], 1, "", "Error response: No such container")
        removed = subprocess.CompletedProcess([], 0, "", "")
        with patch("phyaos.experiment_runner.subprocess.run", side_effect=[
            subprocess.TimeoutExpired(["docker"], 0.5), missing, removed,
        ]) as command:
            with self.assertRaisesRegex(ExperimentError, "time limit"):
                run_program(PROGRAM, "experiment.py", [], self.logs, lambda: 5, Event(), runner)
        self.assertEqual(command.call_count, 3)
        self.assertEqual(command.call_args_list[1].args[0], command.call_args_list[2].args[0])

    def test_bootstrap_passes_real_stdin_and_a_real_script_file(self):
        from phyaos.experiment_runner import CONTAINER_BOOTSTRAP
        from base64 import b64encode

        source = b"import json, os, pathlib\nprint(json.dumps([os.read(0, 256).decode(), pathlib.Path(__file__).is_file()]))"
        payload = json.dumps([b64encode(source).decode(), "[21]", "experiment.py"])
        self.logs.mkdir()
        result = run_python([sys.executable, "-I", "-B", "-c", CONTAINER_BOOTSTRAP], input=payload,
                            cwd=self.logs, capture_output=True, text=True, check=True)
        self.assertEqual(json.loads(result.stdout), ["[21]", True])

    def test_logs_are_capped_while_a_program_is_running(self):
        program = b"import sys; sys.stdout.buffer.write(b'x' * (8 * 1024 * 1024))\n"
        with self.assertRaisesRegex(ExperimentError, "output limit"):
            run_program(program, "experiment.py", [], self.logs, lambda: 10, Event())
        self.assertLessEqual((self.logs / "stdout.log").stat().st_size, MAX_OUTPUT_BYTES)

@unittest.skipUnless(os.getenv("PHYAOS_DOCKER_TEST_IMAGE"), "no local Docker test image requested")
class LiveDockerTests(unittest.TestCase):
    def setUp(self):
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.logs = Path(temporary.name)
        self.runner = DockerRunner.resolve(os.environ["PHYAOS_DOCKER_TEST_IMAGE"], lambda: 30)
        self.containers = []

    def observe_attach(self, command, prompt, cwd, logs, timeout, **options):
        self.containers.append(command[-1])
        output = subprocess.check_output(
            [self.runner.executable, "container", "inspect", command[-1]], text=True, timeout=15
        )
        container, = json.loads(output)
        config = container["HostConfig"]
        self.assertEqual(container["Image"], self.runner.image_id)
        self.assertEqual(container["Config"]["User"], "65534:65534")
        self.assertTrue(config["ReadonlyRootfs"])
        self.assertEqual(config["NetworkMode"], "none")
        self.assertIn("ALL", config["CapDrop"])
        self.assertFalse(config.get("Binds"))
        self.assertFalse(any(mount["Type"] in {"bind", "volume"} for mount in container["Mounts"] or []))
        return execute(command, prompt, cwd, logs, timeout, **options)

    def assert_containers_removed(self, count):
        self.assertEqual(len(set(self.containers)), count)
        output = subprocess.check_output(
            [self.runner.executable, "container", "ls", "--all", "--format", "{{.Names}}"],
            text=True, timeout=15
        )
        self.assertTrue(set(self.containers).isdisjoint(output.splitlines()))

    def test_live_docker_runs_candidate_and_scorer_in_separate_isolated_containers(self):
        scorer = b"import json, sys; print(json.dumps({'score': sum(json.load(sys.stdin)['input'])}))\n"
        with patch("phyaos.experiment_runner.execute", side_effect=self.observe_attach):
            payload, _ = run_program(PROGRAM, "experiment.py", [3], self.logs / "experiment",
                                     lambda: 30, Event(), self.runner)
            scored, _ = run_program(scorer, "evaluate.py", payload, self.logs / "evaluation",
                                    lambda: 30, Event(), self.runner)
        self.assertEqual(payload, {"input": [3]})
        self.assertEqual(scored, {"score": 3})
        self.assert_containers_removed(2)

    def test_live_docker_removes_running_container_after_timeout(self):
        program = b"import time; print('started', flush=True); time.sleep(30)\n"
        with patch("phyaos.experiment_runner.execute", side_effect=self.observe_attach):
            with self.assertRaisesRegex(ExperimentError, "time limit"):
                run_program(program, "experiment.py", [], self.logs / "timeout", lambda: 6,
                            Event(), self.runner)
        self.assertEqual((self.logs / "timeout" / "stdout.log").read_text().strip(), "started")
        self.assert_containers_removed(1)

    def test_live_docker_scores_workflow_after_approval(self):
        from phyaos.research_workflow import ResearchWorkflow

        source = "import json,sys\nrows=json.load(sys.stdin)\nassert rows == [2]\nprint(json.dumps([4]))\n"
        scorer = ("import json,sys\npayload=json.load(sys.stdin)\n"
                  "assert payload['split'] == 'holdout'\n"
                  "print(json.dumps({'score': int(payload['cases']['targets'] != payload['predictions'])}))\n")
        plan = {"schema_version": 1, "project": "docker-scoring", "description": "Docker scoring fixture",
                "parallelism": 1, "max_seconds": 60, "steps": [{
                    "id": "score", "after": [], "approval": True, "attempts": 1, "timeout": 45,
                    "action": "autoresearch-score", "inputs": {
                        "source": source, "scorer": scorer, "cases": {"inputs": [2], "targets": [4]},
                        "split": "holdout", "image_id": self.runner.image_id,
                    },
                }]}
        workflow = ResearchWorkflow(self.logs)
        with patch("phyaos.experiment_runner.execute", side_effect=self.observe_attach):
            self.assertEqual(workflow.run(plan)["status"], "waiting_approval")
            self.assertFalse(self.containers)
            result = workflow.run(plan, approve=("score", "Docker fixture reviewer"))
        self.assertEqual(result["status"], "succeeded", result["steps"])
        self.assertEqual(result["steps"]["score"]["output"]["score"], 0)
        files = result["steps"]["score"]["attempts"][0]["artifacts"]
        self.assertIn("trial/experiment/stdout.log", files)
        self.assertIn("trial/evaluator/stdout.log", files)
        self.assert_containers_removed(2)


run_python = subprocess.run
