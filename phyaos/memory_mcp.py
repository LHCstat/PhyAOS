"""Optional read-only stdio MCP transport for one local memory project."""

import argparse
from pathlib import Path

from .memory import nonempty
from .memory_service import MemoryService


def build_server(state_dir: Path, project: str):
    from mcp.server import MCPServer
    from mcp.server.mcpserver.exceptions import ToolError
    from mcp.types import ToolAnnotations

    project = nonempty(project, "Project")
    service = MemoryService(state_dir)
    server = MCPServer("PhyAOS Project Memory")

    @server.tool(annotations=ToolAnnotations(read_only_hint=True, open_world_hint=False), structured_output=False)
    def memory_recall(query: str | None = None, limit: int = 12, max_chars: int = 4000) -> str:
        """Retrieve bounded, sourced context from the configured local project."""
        try:
            return service.context(project, query, limit=limit, max_chars=max_chars)["markdown"]
        except ValueError as error:
            raise ToolError(str(error)) from error

    return server


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--state-dir", required=True, type=Path)
    parser.add_argument("--project", required=True)
    args = parser.parse_args(argv)
    try:
        server = build_server(args.state_dir, args.project)
    except ImportError as error:
        if not error.name or error.name.split(".")[0] != "mcp":
            raise
        parser.error('Install the optional MCP Python SDK with pip install "mcp>=2,<3"')
    except (OSError, ValueError) as error:
        parser.error(str(error))
    server.run(transport="stdio")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
