import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest

from phyaos.memory import MemoryStore


def candidate(content, *, kind="fact", key="cutoff", source="output/calculation.json", **extra):
    return {"kind": kind, "key": key, "content": content, "source": source, **extra}


class MemoryServiceTests(unittest.TestCase):
    def setUp(self):
        from phyaos.memory_service import MemoryService

        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.service = MemoryService(self.root)

    def test_atomic_curation_and_idempotent_run_replay(self):
        with self.assertRaisesRegex(ValueError, "source"):
            self.service.ingest_run("p", "bad", [candidate("500 eV"), candidate("600 eV", source="")])
        self.assertEqual(self.service.context("p")["entries"], [])
        with self.assertRaisesRegex(ValueError, "Unsupported.*verification"):
            self.service.ingest_run("p", "bad", [candidate("500 eV", verification="verified")])
        first = self.service.ingest_run("p", "r1", [candidate("500 eV\r\n repeated")])
        replay = self.service.ingest_run("p", "r1", [candidate(" 500 eV\n repeated ")])
        self.service.ingest_run("p", "r2", [candidate("500 eV\n repeated", source="other.txt")])
        self.assertEqual(first["entries"][0]["id"], replay["entries"][0]["id"])
        self.assertEqual((first["recorded"], replay["duplicates"]), (1, 1))
        history = self.service.inspect("p", "fact", "cutoff")
        self.assertEqual(len(history["versions"]), 1)
        self.assertEqual([s["source"] for s in history["versions"][0]["sources"]],
                         ["run:r1#output/calculation.json", "run:r2#other.txt"])

    def test_retrieval_is_relevant_bounded_and_preserves_conflict_status(self):
        self.service.ingest_run("p", "r1", [candidate("Verify the cutoff near 500 eV.")])
        self.service.ingest_run("p", "r2", [candidate("Alternative 600 eV setting.", source="new.txt")])
        self.service.ingest_run("p", "r3", [candidate("任务：核实电子收敛与离子收敛", kind="task", key="relax")])
        self.service.ingest_run("q", "r4", [candidate("Confidential cutoff from another project.")])
        first = self.service.context("p", "verify the cutoff", limit=1, max_chars=650)
        self.assertEqual(first, self.service.context("p", "verify the cutoff", limit=1, max_chars=650))
        self.assertLessEqual(len(first["markdown"]), 650)
        self.assertIn("CONFLICT", first["markdown"])
        self.assertIn("500 eV", first["markdown"])
        self.assertIn("600 eV", first["markdown"])
        self.assertNotIn("Confidential", first["markdown"])
        self.assertEqual({row["status"] for row in first["entries"]}, {"conflict"})
        short = self.service.context("p", "cutoff", limit=1, max_chars=300)
        self.assertLessEqual(len(short["markdown"]), 300)
        self.assertIn("CONFLICT", short["markdown"])
        self.assertEqual(self.service.context("p", "如何核实离子收敛？")["entries"][0]["key"], "relax")
        self.assertEqual(self.service.context("p", "nonexistent phrase")["entries"], [])

    def test_only_reviewed_facts_are_verified_and_hypotheses_remain_distinct(self):
        result = self.service.ingest_run("p", "r1", [candidate("500 eV"), candidate("It may be 600 eV", kind="hypothesis")])
        fact, hypothesis = result["entries"]
        self.assertEqual((fact["trust"], hypothesis["trust"]), ("unverified", "hypothesis"))
        with self.assertRaisesRegex(ValueError, "selected fact"):
            self.service.verify_fact("p", hypothesis["id"], reviewer="reviewer", source="run log", reason="checked")
        same = self.service.verify_fact("p", fact["id"], reviewer="reviewer", source="source.md", reason="checked")
        self.assertEqual(same["trust"], "verified")
        history = self.service.inspect("p", "fact", "cutoff")
        self.assertEqual(history["versions"][0]["verification"]["reviewer"], "reviewer")
        self.assertEqual(history["events"][-1]["action"], "verified")
        self.service.ingest_run("p", "r2", [candidate("We now use 600 eV")])
        context = self.service.context("p", "cutoff")["markdown"]
        self.assertIn("verified", context)
        self.assertIn("unverified", context)
        self.assertIn("hypothesis", context)
        self.assertIn("CONFLICT", context)

    def test_expiry_is_visible_in_inspection_and_cannot_be_reset_by_duplicate(self):
        expires = "2030-01-02T11:00:00+08:00"
        self.service.ingest_run("p", "first", [candidate("Timeout of 30 s", expires_at=expires)])
        self.service.ingest_run("p", "duplicate", [candidate("Timeout of 30 s", expires_at="2040-01-01T00:00:00Z")])
        self.assertIn("Timeout of 30 s", self.service.context("p", as_of="2030-01-02T02:59:59Z")["markdown"])
        stale = self.service.context("p", as_of="2030-01-02T03:00:00Z")
        self.assertEqual(stale["entries"], [])
        self.assertEqual(stale["stale_entries"], 1)
        history = self.service.inspect("p", "fact", "cutoff", as_of="2030-01-02T03:00:00Z")
        self.assertTrue(history["versions"][0]["stale"])
        self.assertEqual(history["versions"][0]["expires_at"], "2030-01-02T03:00:00.000000+00:00")

    def test_legacy_store_migrates_and_legacy_facts_get_no_review_claim(self):
        from phyaos.memory_service import MemoryService

        store = MemoryStore(self.root)
        old = store.remember("p", "fact", "cutoff", "legacy value", "legacy input")
        with store.connection() as connection, connection:
            connection.execute("DROP TABLE curation")
            connection.execute("PRAGMA user_version=1")
        service = MemoryService(self.root)
        row = service.inspect("p", "fact", "cutoff")["versions"][0]
        self.assertEqual((row["id"], row["content"], row["trust"]), (old["id"], "legacy value", "unverified"))
        self.assertEqual(store.search("p")[0]["id"], old["id"])

    def test_cli_uses_same_store_for_ingest_recall_and_inspect(self):
        candidate_file = self.root / "run.json"
        candidate_file.write_text(json.dumps([candidate("New cutoff output")]), encoding="utf-8")
        command = [sys.executable, "-B", "-m", "phyaos", "--state-dir", str(self.root), "memory"]
        ingested = subprocess.check_output([*command, "ingest-run", "p", "run-id", str(candidate_file)],
                                           encoding="utf-8", timeout=25)
        self.assertEqual(json.loads(ingested)["recorded"], 1)
        recall = subprocess.check_output([*command, "recall", "p", "--query", "new cutoff"], encoding="utf-8", timeout=25)
        self.assertIn("New cutoff output", recall)
        history = subprocess.check_output([*command, "inspect", "p", "fact", "cutoff"], encoding="utf-8", timeout=25)
        self.assertEqual(json.loads(history)["versions"][0]["sources"][0]["source"], "run:run-id#output/calculation.json")

    def test_existing_handoff_marks_fact_trust_and_omits_expired_curation(self):
        self.service.ingest_run("p", "r1", [candidate("Unreviewed but present")])
        self.service.ingest_run("p", "r2", [candidate("Old value", key="expired", expires_at="2001-01-01T00:00:00Z")])
        handoff = self.service.store.handoff("p")
        self.assertIn("unverified", handoff)
        self.assertIn("Unreviewed but present", handoff)
        self.assertNotIn("Old value", handoff)

    def test_legacy_reads_apply_same_expiry_boundary_and_show_fact_trust(self):
        from unittest.mock import patch

        expiry = "2030-01-02T03:00:00Z"
        self.service.ingest_run("p", "one", [candidate("Expired result", expires_at=expiry)])
        self.service.store.remember("p", "fact", "live", "Current result", "local input")
        with patch("phyaos.memory.now", return_value="2030-01-02T03:00:00+00:00"):
            rows = self.service.store.search("p")
            self.assertEqual([(row["key"], row["trust"]) for row in rows], [("live", "unverified")])
            self.assertNotIn("Expired result", self.service.store.handoff("p"))


if __name__ == "__main__":
    unittest.main()
