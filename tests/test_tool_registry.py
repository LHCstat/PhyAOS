from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Barrier
import unittest

from phyaos.tool_registry import ToolRegistry


def manifest(name="scale", description="Scale the input", tags=None):
    return {
        "schema_version": 1,
        "name": name,
        "description": description,
        "input_schema": {"type": "object", "properties": {"value": {"type": "number"}},
                         "required": ["value"], "additionalProperties": False},
        "output_schema": {"type": "object", "properties": {"result": {"type": "number"}},
                          "required": ["result"], "additionalProperties": False},
        "permissions": ["json-stdio"],
        "tags": ["materials"] if tags is None else tags,
    }


def evaluation(draft, *, status="qualified"):
    return {
        "status": status,
        "source_sha256": draft["source_sha256"],
        "contract_sha256": draft["contract_sha256"],
        "image_id": "sha256:" + "8" * 64,
        "cases_sha256": "1" * 64,
        "checks": [
            {"id": "train-1", "split": "train", "passed": True},
            {"id": "holdout-1", "split": "holdout", "passed": status == "qualified"},
        ],
    }


class ToolRegistryTests(unittest.TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.directory = Path(directory.name)
        self.registry = ToolRegistry(self.directory)

    def stage(self, data=None, source=b"print('tool')\n"):
        draft = self.registry.stage(manifest() if data is None else data, source)
        report = self.registry.add_evaluation(draft["draft_id"], evaluation(draft))
        return draft, report

    def publish(self, draft, report):
        return self.registry.publish(draft["draft_id"], report["evaluation_id"], "reviewer", "json-stdio")

    def test_reopens_exact_source_and_provenance(self):
        source = b"print('tool')\r\n"
        data = manifest()
        draft = self.registry.stage(data, source, origin="agent", agent_run_id="run-1")
        self.assertEqual(draft["status"], "draft")
        self.assertEqual(draft["source_sha256"], sha256(source).hexdigest())
        data["input_schema"]["properties"]["value"]["type"] = "integer"
        reopened = ToolRegistry(self.directory)
        self.assertEqual(reopened.get_draft(draft["draft_id"]), (draft, source))
        self.assertEqual(draft["manifest"], manifest())
        self.assertEqual((draft["origin"], draft["agent_run_id"]), ("agent", "run-1"))
        self.assertEqual(reopened.list_tools(), [])

    def test_evaluation_requires_evidence_bound_to_the_draft(self):
        draft = self.registry.stage(manifest(), b"print('tool')\n")
        full_report = evaluation(draft)
        invalid_reports = {
            "source digest": {"source_sha256": "0" * 64},
            "contract digest": {"contract_sha256": "0" * 64},
            "image tag": {"image_id": "python:latest"},
            "case digest": {"cases_sha256": "not-a-digest"},
            "missing split": {"checks": full_report["checks"][:1]},
            "duplicate check": {"checks": full_report["checks"] + full_report["checks"][:1]},
            "failure": {"checks": evaluation(draft, status="rejected")["checks"]},
            "non-JSON metadata": {"extra": {1, 2}},
        }
        for name, invalid_fields in invalid_reports.items():
            with self.subTest(name=name), self.assertRaises(ValueError):
                self.registry.add_evaluation(draft["draft_id"], {**full_report, **invalid_fields})
        self.assertEqual(self.registry.get_draft(draft["draft_id"])[0]["status"], "draft")

    def test_publish_requires_explicit_scope_and_reviewer(self):
        draft, report = self.stage()
        for reviewer, grant in (("", "json-stdio"), ("reviewer", ""), ("reviewer", "network")):
            with self.subTest(reviewer=reviewer, grant=grant), self.assertRaises(ValueError):
                self.registry.publish(draft["draft_id"], report["evaluation_id"], reviewer, grant)
        self.assertEqual(self.registry.list_tools(), [])
        published = self.publish(draft, report)
        self.assertEqual((published["reviewer"], published["permission"]), ("reviewer", "json-stdio"))
        self.assertEqual(published["evaluation_id"], report["evaluation_id"])
        self.assertEqual(self.registry.get_draft(draft["draft_id"])[0]["status"], "published")
        self.assertEqual(self.registry.get_tool("scale")[0], published)
        with self.assertRaises(ValueError):
            self.registry.add_evaluation(draft["draft_id"], evaluation(draft))

    def test_latest_rejection_blocks_an_earlier_success(self):
        draft, success = self.stage()
        rejected = self.registry.add_evaluation(draft["draft_id"], evaluation(draft, status="rejected"))
        self.assertNotEqual(success["evaluation_id"], rejected["evaluation_id"])
        for report in (success, rejected):
            with self.subTest(report=report["status"]), self.assertRaises(ValueError):
                self.publish(draft, report)
        self.assertEqual(self.registry.get_draft(draft["draft_id"])[0]["status"], "rejected")
        self.assertEqual(self.registry.list_tools(), [])

    def test_cross_name_duplicate_is_rejected_even_with_new_catalog_metadata(self):
        draft, report = self.stage()
        self.publish(draft, report)
        duplicate, duplicate_report = self.stage(manifest("alias", "Renamed tool", ["fit"]))
        with self.assertRaises(ValueError):
            self.publish(duplicate, duplicate_report)
        with self.assertRaises(ValueError):
            self.registry.get_tool("alias")
        changed = manifest("alias", "Different interface")
        changed["input_schema"]["properties"]["value"]["type"] = "integer"
        new_draft, new_report = self.stage(changed)
        self.assertEqual(self.publish(new_draft, new_report)["version"], 1)

    def test_releases_have_stable_order_search_and_immutable_versions(self):
        for name, source, description in (
            ("scale", b"print('version 1')\n", "Scale the input"),
            ("offset", b"print('offset')\n", "Add an offset"),
            ("scale", b"print('version 2')\n", "Scale the input"),
        ):
            draft, report = self.stage(manifest(name, description), source)
            self.publish(draft, report)

        result = self.registry.list_tools()
        self.assertEqual([(item["name"], item["version"]) for item in result],
                         [("offset", 1), ("scale", 2), ("scale", 1)])
        self.assertEqual(self.registry.list_tools("MATERIALS"), result)
        self.assertEqual(self.registry.list_tools("scale the input"), result[1:])
        self.assertEqual(self.registry.list_tools("version 1"), [])
        self.assertEqual(self.registry.get_tool("scale"), (result[1], b"print('version 2')\n"))
        self.assertEqual(self.registry.get_tool("scale", 1), (result[2], b"print('version 1')\n"))
        json.dumps(result, allow_nan=False)

    def test_concurrent_publications_allocate_distinct_versions(self):
        prepared = [self.stage(source=f"print({index})\n".encode()) for index in range(2)]
        ready = Barrier(len(prepared))

        def publish(item):
            registry = ToolRegistry(self.directory)
            draft, report = item
            ready.wait(timeout=5)
            return registry.publish(draft["draft_id"], report["evaluation_id"], "reviewer", "json-stdio")

        with ThreadPoolExecutor(max_workers=len(prepared)) as pool:
            results = list(pool.map(publish, prepared))
        self.assertEqual({result["version"] for result in results}, {1, 2})
        self.assertEqual([result["version"] for result in self.registry.list_tools()], [2, 1])


if __name__ == "__main__":
    unittest.main()
