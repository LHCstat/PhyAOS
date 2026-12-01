from importlib.metadata import PackageNotFoundError, version
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest

from phyaos.memory_service import MemoryService


def has_mcp_v2():
    try:
        return version("mcp").split(".")[0] == "2"
    except PackageNotFoundError:
        return False


@unittest.skipUnless(has_mcp_v2(), "install the optional MCP Python SDK v2")
class MemoryMCPTests(unittest.IsolatedAsyncioTestCase):
    async def test_stdio_exposes_only_a_read_tool_bound_to_one_project(self):
        from mcp import Client, StdioServerParameters

        with TemporaryDirectory() as temporary:
            service = MemoryService(Path(temporary))
            service.store.remember("selected", "process", "cutoff", "visible project result", "run-1")
            service.store.remember("hidden", "process", "cutoff", "private project result", "run-2")
            server = StdioServerParameters(command=sys.executable, args=[
                "-B", "-m", "phyaos.memory_mcp", "--state-dir", temporary, "--project", "selected",
            ])
            async with Client(server) as client:
                tools = (await client.list_tools()).tools
                self.assertEqual([tool.name for tool in tools], ["memory_recall"])
                self.assertNotIn("project", tools[0].input_schema.get("properties", {}))
                self.assertTrue(tools[0].annotations.read_only_hint)
                result = await client.call_tool("memory_recall", {"query": "cutoff", "max_chars": 300})
                self.assertFalse(result.is_error)
                self.assertIn("visible project result", result.content[0].text)
                self.assertNotIn("private project result", result.content[0].text)


if __name__ == "__main__":
    unittest.main()
