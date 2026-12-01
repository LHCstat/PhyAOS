"""CLI entry point for local research workflows."""

from pathlib import Path

from .research_plan import parse_plan
from .research_workflow import ResearchWorkflow


def add_research_command(commands):
    research = commands.add_parser("research", help="run or resume a frozen research workflow")
    research.add_argument("task", type=Path)
    operation = research.add_mutually_exclusive_group()
    operation.add_argument("--approve", nargs=2, metavar=("STEP", "REVIEWER"))
    operation.add_argument("--retry-interrupted", metavar="STEP",
                           help="retry after confirming the previous attempt has stopped")


def run_research_command(args):
    with args.task.open("rb") as stream:
        content = stream.read(1024 * 1024 + 4)
        if len(content) > 1024 * 1024 + 3:
            raise ValueError("Research plan exceeds its byte limit")
    plan = parse_plan(content.decode("utf-8-sig"))
    return ResearchWorkflow(args.state_dir).run(plan, approve=args.approve,
                                                retry_interrupted=args.retry_interrupted)
