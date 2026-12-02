"""CLI entry point for local research workflows."""

from pathlib import Path

from .experiment_runner import load_json
from .research_plan import MAX_PLAN_BYTES, parse_task
from .research_workflow import ResearchWorkflow


def add_research_command(commands):
    research = commands.add_parser("research", help="run or resume a frozen research workflow")
    research.add_argument("task", type=Path)
    research.add_argument("--plan-sha256", help="verify a saved JSON adoption using this independent plan SHA-256")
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

    planning = commands.add_parser("research-plan", help="prepare and verify proposed research plans offline")
    actions = planning.add_subparsers(dest="planning_action", required=True)
    prepare = actions.add_parser("prepare", help="freeze a goal, allowed actions and execution limits")
    prepare.add_argument("goal", type=Path)
    prepare.add_argument("--project", required=True)
    prepare.add_argument("--action", action="append", required=True, metavar="ACTION")
    prepare.add_argument("--max-seconds", metavar="SECONDS", required=True)
    prepare.add_argument("--parallelism", type=int, required=True)
    adopt = actions.add_parser("adopt", help="verify and normalize a proposal without executing it")
    adopt.add_argument("request", type=Path)
    adopt.add_argument("proposal", type=Path)
    adopt.add_argument("--sha256", required=True, help="independently recorded planning request SHA-256")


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


def _read_document(path):
    with path.open("rb") as stream:
        content = stream.read(MAX_PLAN_BYTES + 4)
        if len(content) > MAX_PLAN_BYTES + 3:
            raise ValueError("Research plan exceeds its byte limit")
    return content.decode("utf-8-sig")


def _planning_json(source):
    try:
        return load_json(source, unique_keys=True, preserve_decimal=True)
    except RecursionError as error:
        raise ValueError("Planning JSON is nested too deeply") from error


def run_planning_command(args):
    from .research_planning import adopt_planning_proposal, prepare_planning_request

    if args.planning_action == "prepare":
        return prepare_planning_request(_read_document(args.goal), args.project, allowed_actions=args.action,
                                        max_seconds=_planning_json(args.max_seconds), parallelism=args.parallelism)
    return adopt_planning_proposal(_planning_json(_read_document(args.request)),
                                   _planning_json(_read_document(args.proposal)),
                                   expected_request_sha256=args.sha256)


def run_research_command(args):
    pin = getattr(args, "plan_sha256", None)
    if pin is None:
        plan = parse_task(_read_document(args.task))
    else:
        from .research_planning import validate_adopted_plan

        plan = validate_adopted_plan(_planning_json(_read_document(args.task)), expected_plan_sha256=pin)
    return ResearchWorkflow(args.state_dir).run(plan, approve=args.approve,
                                                retry_interrupted=args.retry_interrupted, **agent_options(args))
