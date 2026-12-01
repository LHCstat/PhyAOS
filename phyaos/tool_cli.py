"""Command-line interface for the JSON tool registry."""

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


def read_json(path):
    return load_json(path.read_text(encoding="utf-8-sig"), unique_keys=True)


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
