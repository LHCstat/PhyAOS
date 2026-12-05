"""Exercise the console's catalog endpoints against real persisted fixtures."""

from pathlib import Path
from stat import S_IFREG
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import TestCase, mock

from phyaos.console_catalogs import catalog_get, catalog_post
from phyaos.memory import MemoryStore
from phyaos.phybench import freeze_manifest
from phyaos.research_workflow import ResearchWorkflow
from phyaos.runtime import write_json


class ConsoleCatalogTests(TestCase):
    def setUp(self):
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.state_dir = Path(temporary.name)

    def get(self, path, **query):
        return catalog_get(self.state_dir, f"/api/{path}", {key: [value] for key, value in query.items()})

    def post(self, path, body):
        return catalog_post(self.state_dir, f"/api/{path}", body)

    def test_projects_include_workflows_and_support_metadata_updates(self):
        ResearchWorkflow(self.state_dir).run({
            "schema_version": 1, "project": "spectroscopy", "description": "Observe a line.",
            "steps": [{"id": "check", "action": "assert-equal", "inputs": {"actual": 2, "expected": 2}}],
        })
        MemoryStore(self.state_dir).remember("本机记录", "fact", "band", "Visible from CLI memory.", "record")
        self.assertEqual({row["id"] for row in self.get("projects")["projects"]}, {"spectroscopy", "本机记录"})
        project = {"id": "spectroscopy", "name": "光谱", "description": "核对谱线"}
        self.assertEqual(self.post("projects", project), {"project": project})
        listing = {row["id"]: row for row in self.get("projects")["projects"]}
        self.assertEqual(listing["spectroscopy"], project)
        self.assertEqual(listing["本机记录"]["name"], "本机记录")
        with self.assertRaises(ValueError):
            self.post("projects", {**project, "id": "../escaped"})

    def test_memory_resolves_only_the_requested_project(self):
        store = MemoryStore(self.state_dir)
        first = store.remember("spectroscopy", "fact", "peak", "peak at 70", "run-1")
        store.remember("spectroscopy", "fact", "peak", "peak at 73", "run-2")
        store.remember("unrelated", "fact", "peak", "other observation", "run-3")
        entries = self.get("memory", project="spectroscopy", q="peak")["entries"]
        self.assertEqual(len(entries), 2)
        self.assertTrue(all(row["status"] == "conflict" for row in entries))
        request = {"project": "unrelated", "entry_id": first["id"], "reason": "rechecked calculation"}
        with self.assertRaises(ValueError):
            self.post("memory/resolve", request)
        self.post("memory/resolve", {**request, "project": "spectroscopy"})
        selected, = self.get("memory", project="spectroscopy")["entries"]
        self.assertEqual((selected["id"], selected["status"]), (first["id"], "selected"))

    def test_agent_listing_reports_offline_discovery(self):
        with mock.patch("phyaos.backend_cli.find_on_path", return_value=None):
            agents = self.get("agents")["agents"]
        self.assertGreaterEqual(len(agents), 2)
        self.assertTrue(all(agent["status"] == "unavailable" for agent in agents))
        self.assertTrue(all(agent["capabilities"] and agent["authentication"] == "not_checked" for agent in agents))

    def test_skill_catalog_exposes_status_without_raw_agent_or_path_fields(self):
        draft_id = "d" * 32
        path = self.state_dir / "skills" / "drafts" / draft_id / "draft.json"
        path.parent.mkdir(parents=True)
        write_json(path, {"schema_version": 1, "draft_id": draft_id, "name": "vacancy-analysis", "status": "drafted",
                          "source": "/private/directory", "reflection": "raw model text"})
        row, = self.get("skills")["skills"]
        self.assertEqual((row["id"], row["name"], row["status"]), (draft_id, "vacancy-analysis", "drafted"))
        self.assertNotIn("source", row)
        self.assertNotIn("reflection", row)

    def test_bench_preserves_canonical_report_and_history(self):
        frozen = freeze_manifest({
            "schema_version": 1, "evidence_kind": "fixture", "baseline": "baseline",
            "arms": [{"id": name, "features": []} for name in ("baseline", "candidate")],
            "controls": {"model": "test", "model_version": "snapshot", "permissions": [],
                         "budget": {"seconds": 60, "tokens": 100, "cost_usd": 1}},
            "tasks": [{"id": "task", "category": "paper-reproduction", "seeds": [42],
                       "input": {"paper": "public fixture"}, "rubric": {"answer": 2}}],
        })
        self.assertEqual(self.get("bench"), {"reports": []})
        report = self.post("bench/compare", {"frozen": frozen, "results": []})
        self.assertEqual((report["baseline"], report["evidence_kind"]), ("baseline", "fixture"))
        self.assertEqual(self.get("bench"), {"reports": [report]})
        with self.assertRaises(ValueError):
            self.post("bench/compare", {"frozen": {**frozen, "manifest_sha256": "0" * 64}, "results": []})
        with self.assertRaises(ValueError):
            self.post("bench/compare", {"frozen": frozen, "results": '[{"arm":"a","arm":"b"}]'})
        with self.assertRaises(ValueError):
            self.post("bench/compare", {"frozen": frozen, "results": '[{"cost":0.100000000000000000001}]'})

    def test_capture_skill_reuses_the_cli_archive(self):
        body = {"name": "vacancy-analysis", "evidence": "The seed was omitted."}
        captured = self.post("skills/capture", body)
        archive = self.state_dir / "skills" / "cases" / body["name"] / f"{captured['id']}.json"
        self.assertTrue(archive.is_file())
        row, = self.get("skills")["skills"]
        self.assertEqual((row["name"], row["case_count"]), (body["name"], 1))

    def test_memory_rejects_multiply_linked_database(self):
        database = self.state_dir.resolve() / "memory.sqlite3"
        original = Path.lstat

        def linked_database(path):
            if path == database:
                return SimpleNamespace(st_mode=S_IFREG, st_nlink=2)
            return original(path)

        with mock.patch.object(Path, "lstat", linked_database):
            with self.assertRaisesRegex(ValueError, "unlinked files"):
                self.get("memory", project="spectroscopy")

    def test_tool_catalog_stages_and_requires_existing_qualification_to_publish(self):
        source = 'print("fixture")'
        draft = self.post("tools/stage", {
            "manifest": {"schema_version": 1, "name": "spectrum", "description": "Calculate a spectrum",
                         "input_schema": True, "output_schema": {"type": "string"}, "permissions": ["json-stdio"]},
            "source": source,
        })["tool"]
        row, = self.get("tools", q="spectrum")["tools"]
        self.assertEqual(row, draft)
        self.assertEqual(row["status"], "draft")
        self.assertIsNone(row["version"])
        self.assertNotIn("source", row)
        with self.assertRaisesRegex(ValueError, "latest qualified evaluation"):
            self.post("tools/publish", {"draft_id": draft["draft_id"], "evaluation_id": "unknown",
                                        "reviewer": "Scientist", "permission": "json-stdio"})
