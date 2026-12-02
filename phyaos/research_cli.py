"""CLI entry point for local research workflows."""

from pathlib import Path

from .research_plan import parse_task
from .research_workflow import ResearchWorkflow


def add_research_command(commands):
    research = commands.add_parser("research", help="run or resume a frozen research workflow")
    research.add_argument("task", type=Path)
    operation = research.add_mutually_exclusive_group()
    operation.add_argument("--approve", nargs=2, metavar=("STEP", "REVIEWER"))
    operation.add_argument("--retry-interrupted", metavar="STEP",
                           help="retry after confirming the previous attempt has stopped")
    permit = research.add_argument_group("operator permit for read-only Agent steps")
    permit.add_argument("--agent-repo", type=Path)
    permit.add_argument("--agent-commit", help="full Git commit ID")
    permit.add_argument("--agent-backend", action="append", help="allowed backend in operator preference order")
    permit.add_argument("--max-agent-invocations", type=int)
    permit.add_argument("--include-agent-memory", action="store_true",
                        help="send the archived project memory context to permitted backends")
    permit.add_argument("--allow-conditional-agents", action="store_true")


def agent_options(args):
    repo = getattr(args, "agent_repo", None)
    commit = getattr(args, "agent_commit", None)
    backends = getattr(args, "agent_backend", None)
    limit = getattr(args, "max_agent_invocations", None)
    include_memory = getattr(args, "include_agent_memory", False)
    conditional = getattr(args, "allow_conditional_agents", False)
    values = (repo, commit, backends, limit)
    if all(value is None for value in values) and not (include_memory or conditional):
        return {}
    if any(value is None for value in values):
        raise ValueError("The Agent operator permit requires repository, full commit, backend list, and invocation limit")
    return {"agent_permit": {"repo": str(repo), "base_commit": commit, "backends": backends,
                             "max_invocations": limit, "include_memory": include_memory,
                             "allow_conditional": conditional}}


def run_research_command(args):
    with args.task.open("rb") as stream:
        content = stream.read(1024 * 1024 + 4)
        if len(content) > 1024 * 1024 + 3:
            raise ValueError("Research plan exceeds its byte limit")
    plan = parse_task(content.decode("utf-8-sig"))
    return ResearchWorkflow(args.state_dir).run(plan, approve=args.approve,
                                                retry_interrupted=args.retry_interrupted, **agent_options(args))
