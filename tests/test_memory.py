from contextlib import contextmanager
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from phyaos.memory import MemoryStore
from phyaos.runtime import Runtime, Task


class MemoryTests(unittest.TestCase):
    def setUp(self):
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.memory = MemoryStore(self.root)

    def test_multiple_sources_do_not_create_duplicate_claims(self):
        first = self.memory.remember("demo", "fact", "cell-size", "Our supercell has 16 sites.", "input-A")
        second = self.memory.remember("demo", "fact", "cell-size", "Our supercell has 16 sites.", "check-B")
        self.assertEqual(first["id"], second["id"])
        self.assertEqual([source["source"] for source in second["sources"]], ["input-A", "check-B"])
        self.assertEqual(second["status"], "selected")

    def test_conflict_retains_both_claims_and_audits_resolution(self):
        first = self.memory.remember("demo", "decision", "cutoff", "500 eV", "run-1")
        second = self.memory.remember("demo", "decision", "cutoff", "600 eV", "run-2")
        self.assertEqual(second["status"], "conflict")
        self.assertEqual({row["id"] for row in self.memory.search("demo")}, {first["id"], second["id"]})
        self.memory.resolve("demo", second["id"], "Confirmed against the final input.")
        self.assertEqual([row["id"] for row in self.memory.search("demo")], [second["id"]])
        history = self.memory.history("demo", "decision", "cutoff")
        self.assertEqual(history["events"][-1]["reason"], "Confirmed against the final input.")
        self.assertEqual({row["status"] for row in history["versions"]}, {"selected", "archived"})

    def test_search_is_project_scoped_and_supports_chinese_phrases(self):
        first = self.memory.remember("one", "task", "relax", "电子收敛与离子收敛分开检查", "report-one")
        self.memory.remember("two", "task", "other", "离子收敛检查", "report-two")
        result = self.memory.search("one", query="离子收敛")
        self.assertEqual([row["id"] for row in result], [first["id"]])

    def test_vector_search_uses_one_model_and_cosine_ranking(self):
        best = self.memory.remember("one", "fact", "A", "Closest", "A",
                                   model="test-model", vector=[9, 0])
        self.memory.remember("one", "fact", "B", "Less close", "B",
                             model="test-model", vector=[1, 1])
        self.memory.remember("one", "fact", "C", "Different model", "C",
                             model="other-model", vector=[1, 0])
        results = self.memory.search("one", model="test-model", vector=[1, 0])
        self.assertEqual([item["content"] for item in results], ["Closest", "Less close"])
        self.assertEqual(results[0]["id"], best["id"])
        self.assertAlmostEqual(results[0]["similarity"], 1.0)

    def test_handoff_prioritizes_conflicts_and_pending_tasks_with_sources(self):
        self.memory.remember("study", "task", "next", "Check the two disputed outputs.", "run-1")
        self.memory.remember("study", "fact", "cutoff", "500 eV", "input-A")
        self.memory.remember("study", "fact", "cutoff", "600 eV", "input-B")
        self.memory.remember("study", "process", "long", "secondary " * 100, "log-A")
        handoff = self.memory.handoff("study", max_chars=550)
        self.assertLessEqual(len(handoff), 550)
        self.assertIn("CONFLICT", handoff)
        self.assertIn("input-A", handoff)
        self.assertIn("run-1", handoff)
        self.assertIn("omitted", handoff)

    def test_handoff_keeps_conflict_sources_even_when_bodies_exceed_budget(self):
        self.memory.remember("study", "fact", "cutoff", "first " * 1000, "input-A")
        self.memory.remember("study", "fact", "cutoff", "second " * 1000, "input-B")
        result = self.memory.handoff("study", max_chars=400)
        self.assertLessEqual(len(result), 400)
        self.assertIn("CONFLICT", result)
        self.assertIn("input-A", result)
        self.assertIn("input-B", result)
        self.assertIn("omitted", result)

    def test_invalid_embedding_rolls_back_the_whole_new_observation(self):
        self.memory.remember("one", "fact", "seed", "seed", "A", model="model-A", vector=[1, 1])
        with self.assertRaisesRegex(ValueError, "2 dimensions"):
            self.memory.remember("one", "fact", "invalid", "invalid", "B",
                                 model="model-A", vector=[1, 1, 1])
        self.assertEqual([item["key"] for item in self.memory.search("one")], ["seed"])

    def test_embedding_dimensions_are_isolated_by_project(self):
        self.memory.remember("one", "fact", "first", "first", "A", model="local", vector=[1, 0])
        self.assertEqual(self.memory.search("two", model="local", vector=[1, 0, 0]), [])
        second = self.memory.remember("two", "fact", "second", "second", "B",
                                      model="local", vector=[1, 0, 0])
        matches = self.memory.search("two", model="local", vector=[1, 0, 0])
        self.assertEqual([entry["id"] for entry in matches], [second["id"]])

    def test_a_new_conflict_does_not_revive_rejected_versions(self):
        first = self.memory.remember("one", "fact", "x", "first claim", "A")
        second = self.memory.remember("one", "fact", "x", "second claim", "B")
        self.memory.resolve("one", second["id"], "Confirmed by the input file.")
        third = self.memory.remember("one", "fact", "x", "third claim", "C")
        self.assertEqual({row["id"] for row in self.memory.search("one")}, {second["id"], third["id"]})
        archived = self.memory.history("one", "fact", "x")["versions"][0]
        self.assertEqual((archived["id"], archived["status"]), (first["id"], "archived"))

    def test_handoff_preserves_spaces_within_a_source_path(self):
        self.memory.remember("one", "task", "x", "Review output.", "results/run  2/report.md")
        self.assertIn("results/run  2/report.md", self.memory.handoff("one"))

    def test_history_uses_one_snapshot_for_versions_and_events(self):
        with self.memory.connection() as conn:
            conn.execute("PRAGMA journal_mode=WAL")
        first = self.memory.remember("one", "fact", "cutoff", "500 eV", "source-A")
        writer = MemoryStore(self.root)
        writes = []
        real_connect = self.memory.connection

        def interleave(statement):
            if "SELECT entry_id,action,reason" in statement and not writes:
                writes.append(writer.remember("one", "fact", "cutoff", "600 eV", "source-B"))

        @contextmanager
        def connection_with_writer():
            with real_connect() as conn:
                conn.set_trace_callback(interleave)
                yield conn

        with patch.object(self.memory, "connection", connection_with_writer):
            snapshot = self.memory.history("one", "fact", "cutoff")
        self.assertEqual(len(writes), 1)
        self.assertEqual([entry["id"] for entry in snapshot["versions"]], [first["id"]])
        self.assertEqual([event["entry_id"] for event in snapshot["events"]], [first["id"]])

    def test_a_new_backend_can_continue_using_only_the_exported_memory(self):
        repo = self.root / "repo"
        repo.mkdir()
        subprocess.run(["git", "init", "-q", str(repo)], check=True)
        subprocess.run(["git", "-C", str(repo), "-c", "user.name=Fixture",
                        "-c", "user.email=fixture@example.invalid", "commit", "--allow-empty", "-qm", "fixture"],
                       check=True)
        runtime = Runtime(self.root)
        codex = """
import json, sys
sys.stdin.buffer.read()
message = {'type': 'agent_message', 'text': 'Accepted shifts: -2.5, -1.5, 4.0'}
print(json.dumps({'type': 'item.completed', 'item': message}))
print(json.dumps({'type': 'turn.completed'}))
"""
        claude = """
import json, re, sys
prompt = sys.stdin.buffer.read().decode('utf-8')
values = [float(v) for v in re.search(r'Accepted shifts: ([^\\r\\n]+)', prompt)[1].split(',')]
assert 'first-stage-private-input' not in prompt
print(json.dumps({'type': 'result', 'subtype': 'success', 'result': str(sum(values) / len(values))}))
"""
        with patch("phyaos.runtime.resolve_command", return_value=[sys.executable, "-c", codex]):
            first = runtime.run(Task("first-stage-private-input", "codex", repo))
        self.assertEqual(first.status, "succeeded")
        self.memory.remember("handoff", "process", "screening", first.response, f"run:{first.run_id}")
        context = self.memory.handoff("handoff")
        self.assertIn(first.run_id, context)
        with patch("phyaos.runtime.resolve_command", return_value=[sys.executable, "-c", claude]):
            second = Runtime(self.root).run(Task(context, "claude", repo))
        self.assertEqual(second.status, "succeeded")
        self.assertEqual(json.loads(second.response), 0)
