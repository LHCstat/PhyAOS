"""Command-line integration for the Skill Evolution workflow."""

from pathlib import Path

from .backends import ADAPTERS
from .experiment_runner import load_json
from .skill_evolution import SkillEvolution


def add_skill_commands(commands) -> None:
    root = commands.add_parser("skill", help="capture, evaluate and publish Agent Skill revisions")
    steps = root.add_subparsers(dest="skill_command", required=True)

    capture = steps.add_parser("capture", help="store Markdown evidence from a failed task")
    capture.add_argument("name")
    capture.add_argument("evidence", type=Path)

    propose = steps.add_parser("propose", help="create a Skill draft from captured failures")
    propose.add_argument("directory", type=Path)
    propose.add_argument("--case", required=True, action="append")
    propose.add_argument("--backend", choices=ADAPTERS, required=True)
    propose.add_argument("--timeout", type=float, default=120)

    evaluate = steps.add_parser("evaluate", help="compare the baseline and draft on disjoint test sets")
    evaluate.add_argument("draft_id")
    evaluate.add_argument("--evaluator", type=Path, required=True)
    evaluate.add_argument("--train-cases", type=Path, required=True)
    evaluate.add_argument("--holdout-cases", type=Path, required=True)
    evaluate.add_argument("--timeout", type=float, default=120)
    execution = evaluate.add_mutually_exclusive_group(required=True)
    execution.add_argument("--trust-local-code", action="store_true", help="execute the supplied evaluator locally")
    execution.add_argument("--container-image", help="run the evaluator in a local Linux Docker image")

    publish = steps.add_parser("publish", help="publish a qualified draft after review")
    publish.add_argument("evaluation_id")
    publish.add_argument("--reviewed-by", required=True)


def run_skill_command(args) -> dict:
    skills = SkillEvolution(args.state_dir)
    if args.skill_command == "capture":
        return skills.capture(args.name, args.evidence.read_text(encoding="utf-8-sig"))
    if args.skill_command == "propose":
        return skills.propose(args.directory, tuple(args.case), args.backend, args.timeout)
    if args.skill_command == "evaluate":
        train = load_json(args.train_cases.read_text(encoding="utf-8-sig"), unique_keys=True)
        holdout = load_json(args.holdout_cases.read_text(encoding="utf-8-sig"), unique_keys=True)
        return skills.evaluate(args.draft_id, args.evaluator, train, holdout, args.timeout,
                               container_image=args.container_image)
    return skills.publish(args.evaluation_id, args.reviewed_by)
