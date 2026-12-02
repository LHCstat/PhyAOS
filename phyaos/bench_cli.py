"""Freeze and dispatch PhyBench experiments and compare their results."""

from pathlib import Path

from .experiment_runner import load_json
from .phybench import compare_results, evaluation_request, freeze_manifest, plan_runs


def add_bench_commands(commands):
    bench = commands.add_parser("bench", help="freeze, dispatch and compare PhyBench experiments")
    actions = bench.add_subparsers(dest="bench_action", required=True)
    freeze = actions.add_parser("freeze", help="freeze a benchmark manifest")
    compare = actions.add_parser("compare", help="compare results against a frozen manifest")
    plan = actions.add_parser("plan", help="create candidate requests from an independently pinned manifest")
    evaluator = actions.add_parser("evaluator-request", help="retrieve the private rubric for one verified request")
    for action in (freeze, compare, plan, evaluator):
        action.add_argument("manifest", type=Path)
    compare.add_argument("results", type=Path)
    evaluator.add_argument("run", type=Path)
    for action in (plan, evaluator):
        action.add_argument("--sha256", required=True, help="independently recorded frozen manifest SHA-256")


def _read(path):
    return load_json(path.read_text(encoding="utf-8-sig"), unique_keys=True, preserve_decimal=True)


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
