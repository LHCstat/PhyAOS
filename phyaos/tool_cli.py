"""Command-line interface for the JSON tool registry."""

from argparse import ArgumentTypeError
from pathlib import Path

from .backends import ADAPTERS
from .experiment_runner import load_json


def add_tool_commands(commands):
    tool = commands.add_parser("tool", help="draft, test, approve and call scientific JSON tools")
    action = tool.add_subparsers(dest="tool_action", required=True)
    stage = action.add_parser("stage", help="register an existing script as an unpublished draft")
    stage.add_argument("manifest", type=Path)
    stage.add_argument("source", type=Path)
    propose = action.add_parser("propose", help="ask an Agent to draft a script from a frozen interface")
    propose.add_argument("manifest", type=Path)
    propose.add_argument("need", type=Path)
    propose.add_argument("--backend", choices=ADAPTERS, required=True)
    propose.add_argument("--timeout", type=float, default=120)
    test = action.add_parser("evaluate", help="test a draft in isolated containers")
    test.add_argument("draft_id")
    test.add_argument("cases", type=Path)
    test.add_argument("--image", required=True)
    test.add_argument("--timeout", type=float, default=120)
    publish = action.add_parser("publish", help="approve the latest qualified evidence and permission")
    publish.add_argument("draft_id")
    publish.add_argument("evaluation_id")
    publish.add_argument("--reviewer", required=True)
    publish.add_argument("--permission", choices=("json-stdio",), required=True)
    listing = action.add_parser("list", help="discover published tools and their versions")
    listing.add_argument("--query")
    call = action.add_parser("call", help="execute a published version in its approved image")
    call.add_argument("name")
    call.add_argument("input", type=Path)
    call.add_argument("--version", type=int)
    call.add_argument("--timeout", type=float, default=30)
    discover = action.add_parser("discover", help="match an input against explicitly allowed published tools")
    discover.add_argument("task")
    discover.add_argument("input", type=Path)
    invoke = action.add_parser("invoke", help="run the exact release and input recorded by discovery")
    invoke.add_argument("task")
    invoke.add_argument("report", type=Path)
    invoke.add_argument("input", type=Path)
    invoke.add_argument("--timeout", type=float, default=30)
    for command in (discover, invoke):
        command.add_argument("--allow", required=True, action="append", type=tool_version_pair, metavar="NAME@VERSION")


def tool_version_pair(text: str) -> tuple[str, int]:
    name, marker, version = text.rpartition("@")
    if not marker or not name or not version.isascii() or not version.isdecimal() or not 1 <= len(version) <= 19:
        raise ArgumentTypeError("Tool allowlist entries must name a release as NAME@VERSION")
    return name, int(version)


def read_json(path, *, preserve_decimal=False):
    return load_json(path.read_text(encoding="utf-8-sig"), unique_keys=True, preserve_decimal=preserve_decimal)


def run_tool_command(args):
    from .tool_factory import ToolFactory

    factory = ToolFactory(args.state_dir)
    match args.tool_action:
        case "stage":
            return factory.stage(read_json(args.manifest), args.source.read_bytes())
        case "propose":
            return factory.propose(read_json(args.manifest), args.need.read_text(encoding="utf-8-sig"),
                                   args.backend, timeout=args.timeout)
        case "evaluate":
            return factory.evaluate(args.draft_id, read_json(args.cases), args.image, timeout=args.timeout)
        case "publish":
            return factory.publish(args.draft_id, args.evaluation_id, args.reviewer, args.permission)
        case "list":
            return {"status": "completed", "tools": factory.list_tools(args.query)}
        case "call":
            return factory.call(args.name, read_json(args.input), version=args.version, timeout=args.timeout)
        case "discover":
            from .tool_discovery import discover_tools

            value = read_json(args.input, preserve_decimal=True)
            return discover_tools(factory.registry, args.task, value, allowed=args.allow)
        case "invoke":
            from .tool_discovery import discover_tools, invoke_discovered_tool

            report = read_json(args.report)
            if not isinstance(report, dict) or report.get("status") != "matched":
                raise ValueError("Invocation requires a discovery report with one selected release")
            value = read_json(args.input, preserve_decimal=True)
            current = discover_tools(factory.registry, args.task, value, allowed=args.allow)
            if current["status"] != "matched" or current["selected"] != report.get("selected"):
                raise ValueError("The recorded selection does not match the unique current match for this task and input")
            return invoke_discovered_tool(
                factory, current["selected"], value, allowed=args.allow, timeout=args.timeout,
            )
