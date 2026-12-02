"""Exercise the published catalog and exact-version discovery with local fixtures."""

from contextlib import closing
from importlib.util import find_spec
import json
from pathlib import Path
import sqlite3
import subprocess
import sys
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch


IMAGE = "sha256:" + "b" * 64


@unittest.skipUnless(find_spec("jsonschema"), "install the tools extra")
class ToolDiscoveryTests(unittest.TestCase):
    def setUp(self):
        from phyaos.tool_factory import ToolFactory

        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.factory = ToolFactory(Path(temporary.name))
        self.next_source = 1

    def stage(self, name, description, *, input_schema=None, tags=None):
        source = f"# fixture {self.next_source}\nprint(0)\n".encode("ascii")
        self.next_source += 1
        draft = self.factory.stage({
            "schema_version": 1, "name": name, "description": description,
            "input_schema": {"type": "number"} if input_schema is None else input_schema,
            "output_schema": {"type": "number"}, "permissions": ["json-stdio"],
            "tags": tags or [],
        }, source)
        return draft, source

    def publish(self, name, description, **options):
        draft, source = self.stage(name, description, **options)
        evaluation = self.factory.registry.add_evaluation(draft["draft_id"], {
            "status": "qualified", "image_id": IMAGE,
            "source_sha256": draft["source_sha256"], "contract_sha256": draft["contract_sha256"],
            "cases_sha256": "c" * 64,
            "checks": [{"id": "train-01", "split": "train", "passed": True},
                       {"id": "holdout-01", "split": "holdout", "passed": True}],
        })
        release = self.factory.publish(draft["draft_id"], evaluation["evaluation_id"], "fixture reviewer", "json-stdio")
        return release, source

    def test_cli_rejects_tied_receipt_and_precision_lost_before_execution(self):
        self.publish("first-distance", "Compute distance.")
        self.publish("second-distance", "Compute distance.")
        folder = self.factory.state_dir
        input_path = folder / "input.json"
        report_path = folder / "report.json"
        cmd = [sys.executable, "-m", "phyaos", "--state-dir", str(folder), "tool"]
        allowed = ["--allow", "first-distance@1", "--allow", "second-distance@1"]

        def cli(*args):
            return subprocess.run([*cmd, *map(str, args), *allowed],
                                  capture_output=True, text=True, encoding="utf-8", timeout=20)

        input_path.write_text("0.0", encoding="utf-8")
        discovery = cli("discover", "distance", input_path)
        self.assertEqual(discovery.returncode, 4, discovery.stderr)
        report = json.loads(discovery.stdout)
        self.assertEqual(report["status"], "ambiguous")
        report_path.write_text(json.dumps({**report, "status": "matched", "selected": report["matches"][0]}),
                               encoding="utf-8")
        forged = cli("invoke", "distance", report_path, input_path)
        self.assertEqual(forged.returncode, 2, forged.stderr)
        self.assertIn("unique current match", forged.stderr)
        input_path.write_text("1e-400", encoding="utf-8")
        underflow = cli("discover", "first distance", input_path)
        self.assertEqual(underflow.returncode, 2, underflow.stderr)
        self.assertIn("cannot preserve", underflow.stderr)
        self.assertFalse((self.factory.directory / "calls").exists())

    def test_ranks_only_explicit_published_versions_with_matching_input(self):
        from phyaos.tool_discovery import discover_tools

        exact, _ = self.publish("vacancy-distance", "Calculate a periodic vacancy distance.", tags=["lattice"])
        self.publish("distance-only", "Describe distance between two values.")
        self.publish("vacancy-object", "Periodic vacancy lattice distance.", input_schema={"type": "object"})
        self.publish("private-more-matches", "Periodic vacancy lattice distance.")
        self.publish("thermal-energy", "Return thermal energy.")
        self.stage("draft-only", "Periodic vacancy lattice distance.")
        report = discover_tools(self.factory.registry, "PERIODIC vacancy-distance lattice", 2, allowed=[
            ("distance-only", 1), ("vacancy-object", 1), ("vacancy-distance", 1), ("vacancy-distance", 2),
            ("draft-only", 1), ("thermal-energy", 1),
        ])

        self.assertEqual(report["status"], "matched")
        self.assertEqual(report["selected"]["name"], "vacancy-distance")
        self.assertEqual(report["selected"]["version"], 1)
        self.assertEqual(report["selected"]["contract_sha256"], exact["contract_sha256"])
        self.assertEqual(report["selected"]["matched_keywords"], ["distance", "lattice", "periodic", "vacancy"])
        self.assertEqual([row["name"] for row in report["matches"]], ["vacancy-distance", "distance-only"])
        self.assertEqual({(row["name"], row["version"]): row["reason"] for row in report["excluded"]}, {
            ("vacancy-object", 1): "input_schema_mismatch", ("vacancy-distance", 2): "not_published",
            ("draft-only", 1): "not_published", ("thermal-energy", 1): "keyword_mismatch",
        })
        self.assertNotIn("private-more-matches", repr(report))

    def test_empty_allowlist_does_not_access_the_registry(self):
        from phyaos.tool_discovery import discover_tools

        registry = Mock()
        report = discover_tools(registry, "distance", 2, allowed=[])
        self.assertEqual(report["status"], "no_match")
        self.assertIsNone(report["selected"])
        self.assertEqual(report["matches"], [])
        registry.list_tools.assert_not_called()

    def test_equal_top_versions_are_ambiguous_without_choosing_latest(self):
        from phyaos.tool_discovery import discover_tools, invoke_discovered_tool

        self.publish("distance", "Compute vacancy distance.")
        self.publish("distance", "Compute vacancy distance with a new implementation.")
        allowed = [("distance", 2), ("distance", 1)]
        report = discover_tools(self.factory.registry, "vacancy distance", 2, allowed=allowed)
        self.assertEqual(report["status"], "ambiguous")
        self.assertIsNone(report["selected"])
        self.assertEqual([(match["version"], match["score"]) for match in report["matches"]], [(1, 2), (2, 2)])
        with patch("phyaos.tool_factory.DockerRunner.resolve") as resolve:
            with self.assertRaisesRegex(ValueError, "selection"):
                invoke_discovered_tool(self.factory, report["selected"], 2, allowed=allowed)
        resolve.assert_not_called()

    def test_invokes_the_pinned_version_with_the_existing_output_validator(self):
        from phyaos.tool_discovery import discover_tools, invoke_discovered_tool

        _, source = self.publish("distance", "Compute vacancy distance.")
        allowed = [("distance", 1)]
        selection = discover_tools(self.factory.registry, "vacancy distance", 2, allowed=allowed)["selected"]
        self.publish("distance", "Compute a newer vacancy distance.")

        runner = SimpleNamespace(image_id=IMAGE)
        with (patch.object(self.factory.registry, "get_tool", wraps=self.factory.registry.get_tool) as read_release,
              patch("phyaos.tool_factory.DockerRunner.resolve", return_value=runner) as resolve,
              patch("phyaos.tool_factory.run_program", side_effect=[(4, 0.01), ("incorrect type", 0.01)]) as execute):
            result = invoke_discovered_tool(self.factory, selection, 2, allowed=allowed)
            self.assertEqual({key: result[key] for key in ("name", "version", "output")},
                             {"name": "distance", "version": 1, "output": 4})
            self.assertEqual(execute.call_args.args[:3], (source, "tool.py", 2))
            with self.assertRaisesRegex(ValueError, "Tool output"):
                invoke_discovered_tool(self.factory, selection, 2, allowed=allowed)
        self.assertEqual([call.args[0] for call in resolve.call_args_list], [IMAGE, IMAGE])
        self.assertEqual([call.args for call in read_release.call_args_list], [("distance", 1), ("distance", 1)])

    def test_rejects_inconsistent_published_source_or_manifest_for_both_call_paths(self):
        from phyaos.tool_discovery import discover_tools, invoke_discovered_tool

        for field in ("source", "manifest"):
            with self.subTest(field=field):
                name = f"distance-{field}"
                release, _ = self.publish(name, "Compute vacancy distance.")
                allowed = [(name, 1)]
                selected = discover_tools(self.factory.registry, "vacancy distance", 2, allowed=allowed)["selected"]
                with closing(sqlite3.connect(self.factory.registry.database)) as connection, connection:
                    if field == "source":
                        connection.execute("UPDATE drafts SET source=? WHERE id=?",
                                           (b"# mismatched fixture bytes\n", release["draft_id"]))
                    else:
                        manifest = {**release["manifest"], "input_schema": {"type": "number", "minimum": -3}}
                        connection.execute("UPDATE drafts SET manifest=? WHERE id=?",
                                           (json.dumps(manifest), release["draft_id"]))

                runner = SimpleNamespace(image_id=IMAGE)
                with (patch("phyaos.tool_factory.DockerRunner.resolve", return_value=runner) as resolve,
                      patch("phyaos.tool_factory.run_program", return_value=(4, 0.01)) as execute):
                    with self.assertRaisesRegex(ValueError, field):
                        invoke_discovered_tool(self.factory, selected, 2, allowed=allowed)
                    with self.assertRaisesRegex(ValueError, field):
                        self.factory.call(name, 2, version=1)
                resolve.assert_not_called()
                execute.assert_not_called()

    def test_inconsistent_persisted_approval_blocks_both_call_paths(self):
        from phyaos.tool_discovery import discover_tools, invoke_discovered_tool

        for field, message in (("holdout", "must pass every check"), ("reviewer", "reviewer")):
            with self.subTest(field=field):
                name = f"distance-{field}"
                release, _ = self.publish(name, "Compute vacancy distance.")
                allowed = [(name, 1)]
                selected = discover_tools(self.factory.registry, "distance", 2, allowed=allowed)["selected"]
                with closing(sqlite3.connect(self.factory.registry.database)) as connection, connection:
                    if field == "holdout":
                        report = release["evaluation"]
                        holdout = next(check for check in report["checks"] if check["split"] == "holdout")
                        holdout["passed"] = False
                        connection.execute("UPDATE evaluations SET report=? WHERE id=?",
                                           (json.dumps(report), release["evaluation_id"]))
                    else:
                        connection.execute("UPDATE releases SET reviewer=? WHERE name=? AND version=?",
                                           ("", name, release["version"]))

                runner = SimpleNamespace(image_id=IMAGE)
                with (patch("phyaos.tool_factory.DockerRunner.resolve", return_value=runner) as resolve,
                      patch("phyaos.tool_factory.run_program", return_value=(4, 0.01)) as execute):
                    with self.assertRaisesRegex(ValueError, message):
                        invoke_discovered_tool(self.factory, selected, 2, allowed=allowed)
                    with self.assertRaisesRegex(ValueError, message):
                        self.factory.call(name, 2, version=1)
                resolve.assert_not_called()
                execute.assert_not_called()

    def test_rejects_changed_scope_input_and_release_identity_before_docker(self):
        from phyaos.tool_discovery import discover_tools, invoke_discovered_tool

        self.publish("distance", "Compute vacancy distance.")
        allowed = [("distance", 1)]
        selection = discover_tools(self.factory.registry, "distance", 2, allowed=allowed)["selected"]
        with patch("phyaos.tool_factory.DockerRunner.resolve") as resolve:
            with self.assertRaisesRegex(ValueError, "allowlist"):
                invoke_discovered_tool(self.factory, selection, 2, allowed=[])
            with self.assertRaisesRegex(ValueError, "input"):
                invoke_discovered_tool(self.factory, selection, 3, allowed=allowed)
            with self.assertRaisesRegex(ValueError, "release"):
                invoke_discovered_tool(self.factory, {**selection, "source_sha256": "5" * 64}, 2, allowed=allowed)
        resolve.assert_not_called()

    def test_normalizes_unicode_tokens_and_rejects_wildcards_or_non_json(self):
        from phyaos.tool_discovery import discover_tools

        self.publish("lattice", "计算 配位 距离", tags=["bulk"])
        allowed = [("lattice", 1)]
        report = discover_tools(self.factory.registry, "　配位 ＢＵＬＫ　", 2, allowed=allowed)
        self.assertEqual(report["selected"]["matched_keywords"], ["bulk", "配位"])
        for bad in (("lattice", None), ("lattice", True), ("*", 1), ("lattice", 2**63)):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                discover_tools(self.factory.registry, "lattice", 2, allowed=[bad])
        with self.assertRaisesRegex(ValueError, "finite JSON"):
            discover_tools(self.factory.registry, "lattice", float("nan"), allowed=allowed)


if __name__ == "__main__":
    unittest.main()
