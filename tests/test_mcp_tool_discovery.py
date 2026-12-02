from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest

from test_memory_mcp import has_mcp_v2


@unittest.skipUnless(has_mcp_v2(), "install the optional MCP Python SDK v2")
class ToolMCPTests(unittest.IsolatedAsyncioTestCase):
    async def test_stdio_exposes_scoped_discovery_and_never_runs_a_tied_match(self):
        from mcp import Client, StdioServerParameters
        from phyaos.tool_factory import ToolFactory

        with TemporaryDirectory() as temporary:
            factory = ToolFactory(Path(temporary))
            for index, name in enumerate(("cell-distance", "periodic-distance", "other-distance")):
                draft = factory.stage({"schema_version": 1, "name": name, "description": "Compute distance.",
                    "input_schema": {"type": "number"}, "output_schema": {"type": "number"},
                    "permissions": ["json-stdio"]}, f"# fixture {index}\nprint(0)\n".encode("ascii"))
                evaluated = factory.registry.add_evaluation(draft["draft_id"], {
                    "status": "qualified", "image_id": "sha256:" + "b" * 64,
                    "source_sha256": draft["source_sha256"], "contract_sha256": draft["contract_sha256"],
                    "cases_sha256": "c" * 64, "checks": [
                        {"id": "train", "split": "train", "passed": True},
                        {"id": "holdout", "split": "holdout", "passed": True},
                    ],
                })
                factory.publish(draft["draft_id"], evaluated["evaluation_id"], "test reviewer", "json-stdio")
            server = StdioServerParameters(command=sys.executable, args=[
                "-B", "-m", "phyaos.tool_mcp", "--state-dir", temporary,
                "--allow", "cell-distance@1", "--allow", "periodic-distance@1",
            ])
            async with Client(server) as client:
                tools = {tool.name: tool for tool in (await client.list_tools()).tools}
                self.assertEqual(set(tools), {"tool_discover", "tool_invoke"})
                self.assertTrue(tools["tool_discover"].annotations.read_only_hint)
                self.assertFalse(tools["tool_invoke"].annotations.read_only_hint)
                self.assertEqual(set(tools["tool_invoke"].input_schema["properties"]), {"task", "value"})
                arguments = {"task": "distance", "value": 2}
                discovered = await client.call_tool("tool_discover", arguments)
                self.assertFalse(discovered.is_error)
                report = discovered.structured_content
                self.assertEqual(report["status"], "ambiguous")
                self.assertEqual([match["name"] for match in report["matches"]],
                                 ["cell-distance", "periodic-distance"])
                self.assertIsNone(report["selected"])
                called = await client.call_tool("tool_invoke", arguments)
                self.assertFalse(called.is_error)
                self.assertEqual(called.structured_content, report)
                no_match = await client.call_tool("tool_invoke", {"task": "other", "value": 2})
                self.assertFalse(no_match.is_error)
                self.assertEqual(no_match.structured_content["status"], "no_match")
                self.assertFalse((factory.directory / "calls").exists())
