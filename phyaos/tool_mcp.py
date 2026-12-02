"""Optional stdio MCP transport for an explicitly allowed local tool catalog."""

import argparse
from asyncio import to_thread
from pathlib import Path
import sqlite3
from typing import Any

from .tool_cli import tool_version_pair


def build_server(state_dir: Path, allowed):
    from mcp.server import MCPServer
    from mcp.server.mcpserver.exceptions import ToolError
    from mcp.types import ToolAnnotations

    from .tool_discovery import discover_tools, invoke_discovered_tool, validate_tool_allowlist
    from .tool_factory import ToolFactory

    scope = frozenset(validate_tool_allowlist(allowed))
    factory = ToolFactory(state_dir)
    server = MCPServer("PhyAOS Published Tools")

    @server.tool(annotations=ToolAnnotations(read_only_hint=True, open_world_hint=False))
    def tool_discover(task: str, value: Any) -> dict[str, Any]:
        """Match a research task and JSON input to the configured published releases."""
        try:
            return discover_tools(factory.registry, task, value, allowed=scope)
        except (OSError, ValueError, sqlite3.Error) as error:
            raise ToolError(str(error)) from error

    def invoke(task, value):
        report = discover_tools(factory.registry, task, value, allowed=scope)
        if report["status"] != "matched":
            return report
        result = invoke_discovered_tool(factory, report["selected"], value, allowed=scope)
        return {"status": result["status"], "selected": report["selected"],
                "output": result["output"], "elapsed_seconds": result["elapsed_seconds"]}

    @server.tool(annotations=ToolAnnotations(read_only_hint=False, destructive_hint=False, open_world_hint=False))
    async def tool_invoke(task: str, value: Any) -> dict[str, Any]:
        """Execute only a unique matching release within the configured scope and validate its JSON output."""
        try:
            return await to_thread(invoke, task, value)
        except (OSError, ValueError, sqlite3.Error) as error:
            raise ToolError(str(error)) from error

    return server


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--state-dir", required=True, type=Path)
    parser.add_argument("--allow", required=True, action="append", type=tool_version_pair, metavar="NAME@VERSION")
    args = parser.parse_args(argv)
    try:
        server = build_server(args.state_dir, args.allow)
    except ImportError as error:
        if not error.name or error.name.split(".")[0] not in {"mcp", "jsonschema", "referencing"}:
            raise
        parser.error('Install the tool and MCP dependencies with pip install "phyaos[tools,mcp]"')
    except (OSError, ValueError, sqlite3.Error) as error:
        parser.error(str(error))
    server.run(transport="stdio")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
