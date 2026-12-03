from contextlib import chdir
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory
from time import monotonic, sleep
import unittest
from unittest.mock import patch

from phyaos.backends import ADAPTERS, AgentReply
from phyaos.runtime import Runtime, Task, execute, find_on_path, resolve_command, write_json


def git(path, *args):
    return subprocess.check_output(
        ["git", "-C", str(path), *args], stderr=subprocess.PIPE, text=True
    ).strip()


class JsonWriteTests(unittest.TestCase):
    def test_atomic_replacement_retries_transient_windows_sharing_conflict(self):
        with TemporaryDirectory() as directory:
            target = Path(directory) / "state.json"
            write_json(target, {"revision": 1})
            old_replace = Path.replace
            attempts = []

            def replace(source, destination):
                attempts.append(destination)
                if len(attempts) < 3:
                    self.assertEqual(json.loads(target.read_bytes()), {"revision": 1})
                    error = PermissionError("temporary Windows sharing conflict")
                    error.winerror = 5 if len(attempts) == 1 else 32
                    raise error
                return old_replace(source, destination)

            with patch.object(Path, "replace", replace):
                write_json(target, {"revision": 2})
            self.assertEqual(len(attempts), 3)
            self.assertEqual(json.loads(target.read_bytes()), {"revision": 2})
            self.assertEqual(list(Path(directory).iterdir()), [target])


class AdapterTests(unittest.TestCase):
    def test_backend_output_has_one_common_result(self):
        cases = {
            "codex": '\n'.join((
                '{"type":"thread.started","thread_id":"session"}',
                '{"type":"item.completed","item":{"type":"agent_message","text":"你好"}}',
                '{"type":"turn.completed","usage":{"input_tokens":3}}',
            )),
            "claude": '{"subtype":"success","type":"result","is_error":false,'
                      '"result":"你好","session_id":"session","usage":{"input_tokens":3}}',
            "antigravity": '{"event":"result","result":{"status":"SUCCESS","response":"你好",'
                           '"conversation_id":"session","usage":{"input_tokens":3}}}',
        }
        for backend, output in cases.items():
            with self.subTest(backend=backend):
                self.assertEqual(
                    ADAPTERS[backend].parse(output.splitlines()),
                    AgentReply("你好", "session", {"input_tokens": 3}),
                )

    def test_partial_or_rejected_turn_is_not_success(self):
        cases = {
            "codex": '{"type":"item.completed","item":{"type":"agent_message","text":"partial"}}',
            "claude": '{"type":"result","is_error":true,"subtype":"error_max_turns"}',
            "antigravity": '{"event":"result","result":{"status":"SUCCESS",'
                           '"finished_reason":"print_timeout","response":"partial"}}',
        }
        for backend, output in cases.items():
            with self.subTest(backend=backend):
                with self.assertRaises(ValueError):
                    ADAPTERS[backend].parse(output.splitlines())

    def test_antigravity_submits_one_json_message(self):
        prompt = '两行\n"quoted" & more'
        adapter = ADAPTERS["antigravity"]
        self.assertEqual(
            json.loads(adapter.input(prompt)),
            {"event": "user", "message": {"content": prompt}},
        )
        self.assertEqual(len(adapter.input(prompt).splitlines()), 1)

    def test_non_json_numeric_constants_are_rejected(self):
        lines = ['{"type":"result","subtype":"success","result":"ok","usage":{"cost":NaN}}']
        with self.assertRaises(ValueError):
            ADAPTERS["claude"].parse(lines)


class RuntimeTests(unittest.TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.path = Path(directory.name)
        self.repo = self.path / "source with spaces"
        self.repo.mkdir()
        git(self.repo, "init", "-q")
        git(self.repo, "config", "user.email", "fixture@example.invalid")
        git(self.repo, "config", "user.name", "Fixture")
        (self.repo / "sample.txt").write_text("baseline", encoding="utf-8")
        git(self.repo, "add", "sample.txt")
        git(self.repo, "commit", "-qm", "fixture")
        self.runtime = Runtime(self.path / "runs")

    def fake_command(self, body):
        script = self.path / "fake_agent.py"
        script.write_text(body, encoding="utf-8")
        return patch("phyaos.runtime.resolve_command", return_value=[sys.executable, str(script)])

    def test_run_uses_committed_worktree_and_shared_result(self):
        (self.repo / "sample.txt").write_text("working edit", encoding="utf-8")
        body = (
            "import json, pathlib, sys\n"
            "prompt = sys.stdin.buffer.read().decode('utf-8')\n"
            "path = pathlib.Path('sample.txt')\n"
            "reply = path.read_text() + ':' + prompt\n"
            "path.write_text('agent edit')\n"
            "print(json.dumps({'type':'result','subtype':'success','is_error':False,'result':reply}))\n"
        )
        with self.fake_command(body):
            result = self.runtime.run(Task("氧空位", "claude", self.repo, permission="workspace-write"))
        self.assertEqual(result.status, "succeeded")
        self.assertEqual(result.response, "baseline:氧空位")
        self.assertEqual((self.repo / "sample.txt").read_text(), "working edit")
        self.assertEqual((Path(result.worktree) / "sample.txt").read_text(), "agent edit")
        self.assertEqual(self.runtime.result(result.run_id), result)

    def test_timeout_can_be_retried_from_original_commit(self):
        initial = git(self.repo, "rev-parse", "HEAD")
        with self.fake_command("import time\ntime.sleep(30)\n"):
            expired = self.runtime.run(Task("retry me", "claude", self.repo, timeout_seconds=0.2))
        self.assertEqual(expired.status, "timed_out")
        git(self.repo, "commit", "--allow-empty", "-qm", "new head")
        with self.fake_command(
            "print('{\"type\":\"result\",\"subtype\":\"success\","
            "\"is_error\":false,\"result\":\"ok\"}')"
        ):
            retried = self.runtime.retry(expired.run_id, timeout_seconds=5)
        self.assertEqual(retried.status, "succeeded")
        self.assertEqual(retried.previous_run_id, expired.run_id)
        self.assertEqual(retried.base_commit, initial)
        self.assertEqual(git(Path(retried.worktree), "rev-parse", "HEAD"), initial)
        self.assertEqual(self.runtime.result(expired.run_id).status, "timed_out")

    def test_timeout_applies_if_backend_never_reads_a_large_prompt(self):
        started = monotonic()
        with self.assertRaises(subprocess.TimeoutExpired):
            execute([sys.executable, "-c", "import time; time.sleep(6)"],
                    "x" * (1024 * 1024), self.repo, self.path, 0.2)
        self.assertLess(monotonic() - started, 3)

    def test_backend_exit_stops_its_background_child(self):
        script = self.path / "spawn_child.py"
        script.write_text(
            "import subprocess, sys, time\n"
            "subprocess.Popen([sys.executable, '-c', "
            "\"import time; from pathlib import Path; time.sleep(1.5); Path('leaked').touch()\"])\n"
            "time.sleep(0.2)\n"
            "sys.exit(1)\n",
            encoding="utf-8",
        )
        self.assertEqual(execute([sys.executable, str(script)], "", self.repo, self.path, 5), 1)
        # The backend must have exited without leaving its child able to write.
        sleep(1.7)
        self.assertFalse((self.repo / "leaked").exists())

    def test_backend_timeout_respects_the_remaining_shared_deadline(self):
        with self.fake_command("print('{\"type\":\"result\",\"subtype\":\"success\",\"result\":\"ok\"}')"):
            with patch("phyaos.runtime.execute", wraps=execute) as backend:
                result = self.runtime.run(Task("budget", "claude", self.repo, timeout_seconds=60),
                                          deadline=monotonic() + 20)
        self.assertEqual(result.status, "succeeded")
        self.assertLess(backend.call_args.args[-1], 20)

    def test_missing_cli_is_recorded_without_creating_worktree(self):
        with patch("phyaos.runtime.resolve_command", return_value=None):
            result = self.runtime.run(Task("test", "codex", self.repo))
        self.assertEqual(result.status, "unavailable")
        self.assertIsNone(result.worktree)
        self.assertTrue((self.path / "runs" / result.run_id / "result.json").is_file())

    def test_resolver_does_not_select_a_cli_from_an_unlisted_working_directory(self):
        filename = "codex.exe" if os.name == "nt" else "codex"
        fake = self.repo / filename
        fake.write_bytes(b"fixture")
        fake.chmod(0o755)
        with chdir(self.repo), patch("phyaos.runtime.os.get_exec_path", return_value=[str(self.path)]):
            self.assertIsNone(resolve_command("codex", []))

    def test_windows_absolute_path_lookup_adds_pathext_on_python_311(self):
        directory = str(self.path)
        binary = os.path.join(directory, "fixture.EXE")
        with (
            patch("phyaos.runtime.os.name", "nt"),
            patch("phyaos.runtime.os.get_exec_path", return_value=[".", directory]),
            patch("phyaos.runtime.os.environ", {**os.environ, "PATHEXT": ".COM;.EXE;.CMD"}),
            patch("phyaos.runtime.shutil.which", side_effect=lambda name: name if name == binary else None),
        ):
            self.assertEqual(find_on_path("fixture"), binary)

    def test_retry_checks_out_original_objects_even_with_a_git_replace_ref(self):
        with patch("phyaos.runtime.resolve_command", return_value=None):
            first = self.runtime.run(Task("verify original", "claude", self.repo))
        (self.repo / "sample.txt").write_text("substitute", encoding="utf-8")
        git(self.repo, "commit", "-qam", "substitute")
        git(self.repo, "replace", first.base_commit, "HEAD")
        body = (
            "import json, pathlib\n"
            "text = pathlib.Path('sample.txt').read_text()\n"
            "print(json.dumps({'type':'result','subtype':'success','result':text}))\n"
        )
        with self.fake_command(body):
            retried = self.runtime.retry(first.run_id)
        self.assertEqual(retried.response, "baseline")

    def test_cli_returns_json_and_an_unavailable_exit_code(self):
        task_file = self.path / "task.md"
        task_file.write_text("test", encoding="utf-8")
        env = dict(os.environ, PATH=str(Path(shutil.which("git")).parent))
        process = subprocess.run(
            [sys.executable, "-m", "phyaos", "--state-dir", str(self.path / "cli"),
             "run", str(task_file), "--backend", "codex", "--repo", str(self.repo)],
            env=env, capture_output=True, text=True, encoding="utf-8",
        )
        self.assertEqual(process.returncode, 3, process.stderr)
        self.assertEqual(json.loads(process.stdout)["status"], "unavailable")
