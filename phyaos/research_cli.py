"""CLI entry point for local research workflows."""

from pathlib import Path

from .research_plan import MAX_PLAN_BYTES, load_plan_json, parse_task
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
    revise = actions.add_parser("revise", help="prepare another planning round from independently pinned feedback")
    revise.add_argument("request", type=Path)
    revise.add_argument("adoption", type=Path)
    revise.add_argument("evaluation", type=Path)
    revise.add_argument("--request-sha256", required=True)
    revise.add_argument("--adoption-sha256", required=True)
    revise.add_argument("--evaluation-sha256", required=True)
    revise.add_argument("--remaining-seconds", metavar="SECONDS", required=True)
    revise.add_argument("--remaining-rounds", type=int, required=True)
    init_session = actions.add_parser("init-session", help="freeze a shared planning deadline and total round limit")
    init_session.add_argument("session", type=Path)
    init_session.add_argument("request", type=Path)
    init_session.add_argument("--request-sha256", required=True)
    init_session.add_argument("--max-seconds", type=int, required=True)
    init_session.add_argument("--max-rounds", type=int, required=True)
    revise_session = actions.add_parser("revise-session", help="advance a planning session from pinned feedback")
    revise_session.add_argument("session", type=Path)
    revise_session.add_argument("request", type=Path)
    revise_session.add_argument("adoption", type=Path)
    revise_session.add_argument("evaluation", type=Path)
    revise_session.add_argument("--request-sha256", required=True)
    revise_session.add_argument("--adoption-sha256", required=True)
    revise_session.add_argument("--evaluation-sha256", required=True)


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


def run_planning_command(args):
    from .research_planning import adopt_planning_proposal, prepare_planning_request

    if args.planning_action == "prepare":
        return prepare_planning_request(_read_document(args.goal), args.project, allowed_actions=args.action,
                                        max_seconds=load_plan_json(args.max_seconds), parallelism=args.parallelism)
    if args.planning_action == "init-session":
        from .research_planning_session import init_planning_session

        return init_planning_session(
            args.session, load_plan_json(_read_document(args.request)), expected_request_sha256=args.request_sha256,
            max_seconds=args.max_seconds, max_rounds=args.max_rounds,
        )
    if args.planning_action in ("revise", "revise-session"):
        from .research_planning import MAX_EVALUATION_BYTES, revise_planning_request

        request = load_plan_json(_read_document(args.request))
        with args.adoption.open("rb") as stream:
            adoption = stream.read(MAX_PLAN_BYTES + 4)
        with args.evaluation.open("rb") as stream:
            feedback = stream.read(MAX_EVALUATION_BYTES + 1)
        pins = {"expected_request_sha256": args.request_sha256, "expected_adoption_sha256": args.adoption_sha256,
                "expected_feedback_sha256": args.evaluation_sha256}
        if args.planning_action == "revise-session":
            from .research_planning_session import revise_planning_session

            return revise_planning_session(args.session, request, adoption, feedback, **pins)
        return revise_planning_request(
            request, adoption, feedback, **pins,
            remaining_seconds=load_plan_json(args.remaining_seconds), remaining_rounds=args.remaining_rounds,
        )
    return adopt_planning_proposal(load_plan_json(_read_document(args.request)),
                                   load_plan_json(_read_document(args.proposal)),
                                   expected_request_sha256=args.sha256)


def run_research_command(args):
    pin = getattr(args, "plan_sha256", None)
    if pin is None:
        plan = parse_task(_read_document(args.task))
    else:
        from .research_planning import validate_adopted_plan

        adoption = load_plan_json(_read_document(args.task), wrapped=True)
        plan = validate_adopted_plan(adoption, expected_plan_sha256=pin)
    return ResearchWorkflow(args.state_dir).run(plan, approve=args.approve,
                                                retry_interrupted=args.retry_interrupted, **agent_options(args))
