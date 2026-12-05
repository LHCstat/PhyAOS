import json
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event
from time import monotonic, sleep
import unittest
from unittest.mock import patch

from phyaos.console import Console
from phyaos.research_plan import parse_task
from phyaos.research_workflow import ResearchWorkflow
from phyaos.runtime import git, git_commit_file


TASK = '''Inspect a public result.

```phyaos-plan
{"schema_version":1,"project":"workbench","steps":[
 {"id":"read","action":"assert-equal","inputs":{"actual":1,"expected":1}},
 {"id":"review","action":"assert-equal","after":["read"],"approval":true,
  "inputs":{"actual":1,"expected":1}}]}
```
'''


class ConsoleTests(unittest.TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.console = Console(self.root)
        self.addCleanup(self.console.close)

    def test_repository_lookup_pins_head_and_returns_the_worktree_root(self):
        repo = self.root / "public example"
        nested = repo / "subdirectory"
        nested.mkdir(parents=True)
        git(repo, "init", "--quiet")
        first = git_commit_file(repo, "result.txt", b"first", "first", parent=None)
        head = git_commit_file(repo, "result.txt", b"current", "current", parent=first)
        (repo / "result.txt").write_text("uncommitted", encoding="utf-8")
        expected = {"repo": str(repo.resolve()), "base_commit": head}
        self.assertEqual(self.console.read_checkout({"repo": str(nested)}), expected)
        with patch("phyaos.console.Path.cwd", return_value=nested):
            self.assertEqual(self.console.read_checkout({}), expected)
        self.assertEqual((repo / "result.txt").read_text(encoding="utf-8"), "uncommitted")

    def test_repository_lookup_rejects_invalid_or_unborn_repositories(self):
        for source in ("https://github.com/example/repo", "//host/share/repo", "relative/no-repo"):
            with self.subTest(source=source), self.assertRaisesRegex(ValueError, "本机绝对路径"):
                self.console.read_checkout({"repo": source})
        repo = self.root / "empty"
        repo.mkdir()
        with self.assertRaisesRegex(ValueError, "Git 工作树"):
            self.console.read_checkout({"repo": str(repo)})
        git(repo, "init", "--quiet")
        with self.assertRaisesRegex(ValueError, "没有可读取的当前提交"):
            self.console.read_checkout({"repo": str(repo)})

    def test_agent_plan_cannot_reuse_a_run_with_a_different_permit(self):
        task = '''```phyaos-plan
{"schema_version":1,"project":"agent-test","steps":[{"id":"review","action":"agent-run",
  "approval":true,"inputs":{"prompt":"Describe the repository.","backend":"codex","required":["read_only"]}}]}
```'''
        permit = {"repo": str(self.root), "base_commit": "a" * 40, "backends": ["codex"],
                  "max_invocations": 1, "include_memory": False, "allow_conditional": False}
        body = {"task": task, "agent_permit": permit}
        changed = {**body, "agent_permit": {**permit, "base_commit": "b" * 40}}
        release = Event()
        self.addCleanup(release.set)
        run = self.console.engine.run

        def run_after_release(*args, **kwargs):
            if not release.wait(5):
                raise TimeoutError("Test did not release worker")
            return run(*args, **kwargs)

        with patch.object(self.console.engine, "run", side_effect=run_after_release):
            created = self.console.launch(body)
            self.assertEqual(self.console.launch(body), created)
            with self.assertRaisesRegex(ValueError, "另一份 Agent 许可"):
                self.console.launch(changed)
            release.set()
            self.assertEqual(self.settled(created["id"])["status"], "waiting_approval")
        self.assertEqual(self.console.launch(body), created)
        with self.assertRaisesRegex(ValueError, "另一份 Agent 许可"):
            self.console.launch(changed)

    def settled(self, identifier):
        deadline = monotonic() + 10
        while monotonic() < deadline:
            result = self.console.read_run(identifier)
            if not result["active"]:
                return result
            sleep(0.02)
        self.fail("Console worker did not settle")

    def test_observes_cli_archive_and_approves_it_in_place(self):
        original = ResearchWorkflow(self.root).run(parse_task(TASK))
        identifier = original["run_id"]
        self.assertEqual(self.console.read_run(identifier)["status"], "waiting_approval")
        self.assertEqual(self.console.read_run(identifier)["steps"][1]["after"], ["read"])
        self.assertIn("review", self.console.read_approval(identifier, "review"))
        self.console.control(identifier, {"action": "approve", "step": "review", "reviewer": "Scientist"})
        state = self.settled(identifier)
        self.assertEqual(state["status"], "succeeded")
        self.assertEqual(state["steps"][1]["approved_by"], "Scientist")
        self.assertIn(identifier, self.console.read_report(identifier))

    def test_pause_stops_dispatch_and_resume_spends_no_duplicate_attempt(self):
        entered = Event()
        release = Event()
        self.addCleanup(release.set)

        def action(*_):
            entered.set()
            release.wait(5)
            return {"result": "matched"}

        with patch("phyaos.research_workflow.run_action", side_effect=action):
            identifier = self.console.launch({"task": TASK})["id"]
            self.assertTrue(entered.wait(5))
            self.console.control(identifier, {"action": "pause"})
            release.set()
            self.assertEqual(self.settled(identifier)["status"], "paused")
            self.console.control(identifier, {"action": "resume"})
            result = self.settled(identifier)
        self.assertEqual(result["status"], "waiting_approval")
        self.assertEqual(len(result["steps"][0]["attempts"]), 1)

    def test_cancel_records_interruption_and_does_not_launch_successors(self):
        entered = Event()

        def action(_verb, _inputs, _path, _workflow, _deadline, cancel, _root):
            entered.set()
            if cancel.wait(5):
                raise KeyboardInterrupt
            raise ValueError("Cancel was not delivered")

        with patch("phyaos.research_workflow.run_action", side_effect=action):
            identifier = self.console.launch({"task": TASK})["id"]
            self.assertTrue(entered.wait(5))
            self.console.control(identifier, {"action": "cancel"})
            result = self.settled(identifier)
        self.assertEqual(result["status"], "interrupted")
        self.assertEqual([step["status"] for step in result["steps"]], ["interrupted", "pending"])

    def test_rejects_unlisted_artefacts_and_invalid_identifiers(self):
        identifier = ResearchWorkflow(self.root).run(parse_task(TASK))["run_id"]
        with self.assertRaises(FileNotFoundError):
            self.console.read_artifact(identifier, "read", "../../state.json")
        with self.assertRaises(FileNotFoundError):
            self.console.read_run("..")

    def test_bad_sibling_archive_does_not_hide_a_real_run(self):
        result = ResearchWorkflow(self.root).run(parse_task(TASK))
        bad = self.root / "research" / ("a" * 20)
        bad.mkdir()
        (bad / "state.json").write_text('{"schema_version":0}', encoding="utf-8")
        (bad / "plan.json").write_text('{"description":"Corrupt data"}', encoding="utf-8")
        self.assertEqual([row["id"] for row in self.console.list_runs()["runs"]], [result["run_id"]])

    def test_keeps_the_full_archived_memory_approval_preview(self):
        plan = parse_task(TASK)
        candidates = [{"kind": "fact", "key": f"part-{index}", "content": "位" * 2800} for index in range(36)]
        plan["steps"] = [{"id": "retain", "action": "memory-capture", "approval": True,
                          "inputs": {"candidates": candidates}}]
        result = ResearchWorkflow(self.root).run(plan)
        self.assertEqual(result["status"], "waiting_approval")
        directory = self.root / "research" / result["run_id"]
        self.assertGreater((directory / "memory-approvals" / "step-retain.json").stat().st_size, 512 * 1024)
        approved = json.loads(self.console.read_approval(result["run_id"], "retain"))
        self.assertEqual(approved["candidates"], candidates)
