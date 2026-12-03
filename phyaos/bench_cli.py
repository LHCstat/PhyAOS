"""Freeze and dispatch PhyBench experiments and compare their results."""

from pathlib import Path

from .experiment_runner import load_json
from .phybench import MAX_OBSERVATION_BYTES, compare_results, evaluation_request, freeze_manifest, plan_runs, record_result


def add_bench_commands(commands):
    bench = commands.add_parser("bench", help="freeze, dispatch and compare PhyBench experiments")
    actions = bench.add_subparsers(dest="bench_action", required=True)
    freeze = actions.add_parser("freeze", help="freeze a benchmark manifest")
    compare = actions.add_parser("compare", help="compare results against a frozen manifest")
    plan = actions.add_parser("plan", help="create candidate requests from an independently pinned manifest")
    evaluator = actions.add_parser("evaluator-request", help="retrieve the private rubric for one verified request")
    record = actions.add_parser("record", help="bind the exact scorer observation file to a verified run")
    for action in (freeze, compare, plan, evaluator, record):
        action.add_argument("manifest", type=Path)
    compare.add_argument("results", type=Path)
    for action in (evaluator, record):
        action.add_argument("run", type=Path)
    record.add_argument("observation", type=Path)
    for action in (plan, evaluator, record):
        action.add_argument("--sha256", required=True, help="independently recorded frozen manifest SHA-256")


def _read(path):
    try:
        return load_json(path.read_text(encoding="utf-8-sig"), unique_keys=True, preserve_decimal=True)
    except RecursionError as error:
        raise ValueError("PhyBench input JSON is nested too deeply") from error


def run_bench_command(args):
    manifest = _read(args.manifest)
    match args.bench_action:
        case "freeze":
            return freeze_manifest(manifest)
        case "compare":
            return compare_results(manifest, _read(args.results))
        case "plan":
            return plan_runs(manifest, expected_manifest_sha256=args.sha256)
        case "evaluator-request":
            return evaluation_request(manifest, _read(args.run), expected_manifest_sha256=args.sha256)
        case "record":
            run = _read(args.run)
            with args.observation.open("rb") as stream:
                observation = stream.read(MAX_OBSERVATION_BYTES + 1)
            return record_result(manifest, run, observation, expected_manifest_sha256=args.sha256)
