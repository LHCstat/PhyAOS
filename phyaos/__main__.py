"""PhyAOS command-line entry point."""

import argparse
from contextlib import nullcontext, redirect_stdout
from dataclasses import asdict
import json
from pathlib import Path
import sqlite3
import subprocess
import sys

from . import __version__
from .autoresearch import Lab, LabConfig, MetricGuard
from .backend_cli import add_backend_commands, run_backend_command
from .backends import ADAPTERS
from .experiment_runner import load_json
from .memory_cli import add_memory_commands, run_memory_command
from .research_cli import add_research_command, run_research_command
from .runtime import PERMISSIONS, Runtime, Task
from .skill_cli import add_skill_commands, run_skill_command
from .tool_cli import add_tool_commands, run_tool_command


EXIT_CODES = {"succeeded": 0, "unavailable": 3, "failed": 4, "timed_out": 124, "interrupted": 130}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="phyaos")
    parser.add_argument("--version", action="version", version=__version__)
    parser.add_argument("--state-dir", type=Path, default=Path(".phyaos/runs"))
    commands = parser.add_subparsers(dest="command", required=True)

    run = commands.add_parser("run", help="execute a Markdown task")
    run.add_argument("task", type=Path)
    run.add_argument("--backend", choices=ADAPTERS, required=True)
    run.add_argument("--repo", type=Path, default=Path.cwd())
    run.add_argument("--permission", choices=PERMISSIONS, default="read-only")
    run.add_argument("--timeout", type=float, default=120)

    inspect = commands.add_parser("show", help="read a stored result")
    inspect.add_argument("run_id")

    retry = commands.add_parser("retry", help="run the saved task from its original commit")
    retry.add_argument("run_id")
    retry.add_argument("--timeout", type=float)
    retry.add_argument("--allow-incomplete", action="store_true",
                       help="retry a running record after confirming the original process stopped")

    optimize = commands.add_parser("optimize", help="improve a standalone Python experiment")
    optimize.add_argument("problem", type=Path)
    optimize.add_argument("--backend", choices=ADAPTERS, required=True)
    optimize.add_argument("--repo", type=Path, default=Path.cwd())
    optimize.add_argument("--experiment", type=Path, default=Path("experiment.py"),
                          help="path of the committed source experiment relative to the repository")
    optimize.add_argument("--evaluator", type=Path, required=True)
    optimize.add_argument("--train-cases", type=Path, required=True)
    optimize.add_argument("--holdout-cases", type=Path)
    optimize.add_argument("--case-inputs-only", action="store_true",
                          help="give candidates only the inputs field of a cases object")
    optimize.add_argument("--iterations", type=int, default=3)
    optimize.add_argument("--jobs", type=int, default=1, help="maximum concurrent candidates per batch")
    optimize.add_argument("--direction", choices=("min", "max"), default="min")
    optimize.add_argument("--min-improvement", type=float, default=0)
    optimize.add_argument("--guard", action="append", default=[], metavar="METRIC:min|max[:MAX_REGRESSION]",
                          help="limit regression on a secondary metric relative to the original")
    optimize.add_argument("--budget", type=float, default=300, help="overall wall-clock budget in seconds")
    optimize.add_argument("--step-timeout", type=float, default=90, help="per-process limit in seconds")
    execution = optimize.add_mutually_exclusive_group(required=True)
    execution.add_argument("--trust-local-code", action="store_true",
                           help="allow local execution of candidate Python and evaluate.py")
    execution.add_argument("--container-image", help="run candidate and evaluator in a local Linux Docker image")
    discovery = commands.add_parser("discover", help="fit a vacancy energy law from periodic structures")
    discovery.add_argument("dataset", type=Path)
    discovery.add_argument("--backend", choices=("sparse", "pysr"), default="sparse")
    discovery.add_argument("--max-terms", type=int, default=3)
    discovery.add_argument("--seed", type=int, default=0)
    discovery.add_argument("--autoresearch-dir", type=Path,
                           help="create a committed seed and scorer-only datasets for optimize")
    materials = commands.add_parser("materials-import", help="audit local VASP and Wannier90 artifacts")
    materials.add_argument("manifest", type=Path)
    materials.add_argument("--root", type=Path, required=True, help="local directory containing the declared artifacts")
    materials.add_argument("--dataset", action="store_true", help="emit the qualified discover dataset only")
    reproduce = commands.add_parser("reproduce", help="reproduce a research result and archive its evidence")
    reproduce.add_argument("study", choices=("fhs-2005",))
    reproduce.add_argument("--step-timeout", type=float, default=90)
    reproduce.add_argument("--review-backend", choices=ADAPTERS)
    reproduce.add_argument("--materials-dataset", type=Path)
    reproduce.add_argument("--slurm-evidence", type=Path)
    verify = commands.add_parser("verify-reproduction", help="verify a saved research evidence archive")
    verify.add_argument("directory", type=Path)
    arena = commands.add_parser("arena", help="compare scientific hypotheses against measured observations")
    arena.add_argument("specification", type=Path)
    arena.add_argument("--propose-backend", choices=ADAPTERS)
    arena.add_argument("--proposal-timeout", type=float, default=120)
    add_skill_commands(commands)
    add_memory_commands(commands)
    add_tool_commands(commands)
    add_research_command(commands)
    add_backend_commands(commands)
    bench = commands.add_parser("bench", help="freeze and compare PhyBench experiments")
    bench_actions = bench.add_subparsers(dest="bench_action", required=True)
    bench_actions.add_parser("freeze", help="freeze a benchmark manifest").add_argument("manifest", type=Path)
    compare = bench_actions.add_parser("compare", help="compare results against a frozen manifest")
    compare.add_argument("manifest", type=Path)
    compare.add_argument("results", type=Path)
    paper = commands.add_parser("paper", help="freeze and verify paper reproduction sources")
    paper_actions = paper.add_subparsers(dest="paper_action", required=True)
    freeze_paper = paper_actions.add_parser("freeze", help="freeze a local paper source manifest")
    verify_paper = paper_actions.add_parser("verify", help="verify a frozen paper source manifest")
    for action in (freeze_paper, verify_paper):
        action.add_argument("manifest", type=Path)
        action.add_argument("--root", type=Path, required=True)
    verify_paper.add_argument("--sha256", help="independently recorded frozen manifest SHA-256")

    args = parser.parse_args(argv)
    try:
        if args.command == "paper":
            from .paper_intake import freeze_paper_manifest, verify_paper_manifest

            manifest = load_json(args.manifest.read_text(encoding="utf-8-sig"), unique_keys=True)
            if args.paper_action == "freeze":
                report = freeze_paper_manifest(manifest, args.root)
            else:
                report = verify_paper_manifest(manifest, args.root, expected_sha256=args.sha256)
            print(json.dumps(report, ensure_ascii=True, allow_nan=False))
            return 0
        if args.command == "bench":
            from .phybench import compare_results, freeze_manifest

            manifest = load_json(args.manifest.read_text(encoding="utf-8-sig"), unique_keys=True)
            if args.bench_action == "freeze":
                report = freeze_manifest(manifest)
            else:
                results = load_json(args.results.read_text(encoding="utf-8-sig"), unique_keys=True)
                report = compare_results(manifest, results)
            print(json.dumps(report, ensure_ascii=True, allow_nan=False))
            return 0
        if args.command == "research":
            state = run_research_command(args)
            print(json.dumps(state, ensure_ascii=True, allow_nan=False))
            return {"succeeded": 0, "waiting_approval": 5, "interrupted": 130}.get(state["status"], 4)
        if args.command == "backend":
            report, code = run_backend_command(args)
            print(json.dumps(report, ensure_ascii=True, allow_nan=False))
            return code
        if args.command == "materials-import":
            from .materials_import import import_materials

            manifest = load_json(args.manifest.read_text(encoding="utf-8-sig"), unique_keys=True)
            try:
                report = import_materials(manifest, args.root)
            except ModuleNotFoundError as error:
                if error.name not in {"ase", "numpy", "scipy", "sympy"}:
                    raise
                raise ValueError('Install the research extra with pip install -e ".[research]"') from error
            if args.dataset and report["dataset"] is None:
                print("phyaos: materials dataset is blocked. Run without --dataset for the audit report.", file=sys.stderr)
                return 4
            print(json.dumps(report["dataset"] if args.dataset else report, ensure_ascii=True, allow_nan=False))
            return 0 if report["dataset"] is not None else 4
        runtime = Runtime(args.state_dir)
        if args.command == "tool":
            try:
                report = run_tool_command(args)
            except ModuleNotFoundError as error:
                if error.name not in {"jsonschema", "referencing"}:
                    raise
                raise ValueError('Install the tools extra with pip install -e ".[tools]"') from error
            print(json.dumps(report, ensure_ascii=True, allow_nan=False))
            return 0 if report["status"] in ("draft", "qualified", "published", "completed") else 4
        if args.command == "arena":
            from .hypothesis_arena import run_arena

            data = load_json(args.specification.read_text(encoding="utf-8-sig"), unique_keys=True)
            report = run_arena(data, state_dir=args.state_dir, propose_backend=args.propose_backend,
                               proposal_timeout=args.proposal_timeout)
            print(json.dumps(report, ensure_ascii=True, allow_nan=False))
            return 0 if report["status"] == "completed" else 4
        if args.command == "reproduce":
            from .science_reproduction import reproduce

            materials = (load_json(args.materials_dataset.read_text(encoding="utf-8-sig"), unique_keys=True)
                         if args.materials_dataset else None)
            scheduler = (load_json(args.slurm_evidence.read_text(encoding="utf-8-sig"), unique_keys=True)
                         if args.slurm_evidence else None)
            if args.materials_dataset and not isinstance(materials, dict):
                raise ValueError("Materials dataset must be a JSON object")
            if args.slurm_evidence and not isinstance(scheduler, dict):
                raise ValueError("Slurm evidence must be a JSON object")
            outcome = reproduce(args.study, args.state_dir, timeout_seconds=args.step_timeout,
                                review_backend=args.review_backend, materials_dataset=materials,
                                scheduler_payload=scheduler)
            print(json.dumps(outcome, ensure_ascii=True, allow_nan=False))
            if outcome["execution"] != "completed":
                return EXIT_CODES[outcome["execution"]]
            return 0 if outcome["qualification"] == "qualified" else 4
        if args.command == "verify-reproduction":
            from .science_reproduction import verify_reproduction

            print(json.dumps(verify_reproduction(args.directory), ensure_ascii=True, allow_nan=False))
            return 0
        if args.command == "discover":
            from .physics_autoresearch import export_autoresearch

            dataset = load_json(args.dataset.read_text(encoding="utf-8-sig"))
            try:
                from .physics_discovery import discover
                from .physics_models import PySRUnavailable
            except ModuleNotFoundError as error:
                if error.name not in {"ase", "numpy", "sympy"}:
                    raise
                raise ValueError('Install the research extra with pip install -e ".[research]"') from error
            try:
                diagnostics = redirect_stdout(sys.stderr) if args.backend == "pysr" else nullcontext()
                with diagnostics:
                    report, cases = discover(dataset, max_terms=args.max_terms,
                                             backend=args.backend, seed=args.seed)
            except PySRUnavailable as error:
                raise ValueError(str(error)) from error
            except ModuleNotFoundError as error:
                if error.name in {"ase", "scipy"}:
                    raise ValueError('Install the research extra with pip install -e ".[research]"') from error
                raise
            if args.autoresearch_dir:
                report["autoresearch"] = export_autoresearch(args.autoresearch_dir, report, cases)
            print(json.dumps(report, ensure_ascii=True, allow_nan=False))
            return 0
        if args.command == "memory":
            report = run_memory_command(args)
            if isinstance(report, str):
                if hasattr(sys.stdout, "buffer"):
                    sys.stdout.buffer.write(report.encode("utf-8"))
                else:
                    sys.stdout.write(report)
            else:
                print(json.dumps(report, ensure_ascii=True))
            return 0
        if args.command == "skill":
            report = run_skill_command(args)
            print(json.dumps(report, ensure_ascii=True))
            return EXIT_CODES.get(report.get("status"), 0)
        if args.command == "optimize":
            config = LabConfig(
                repo=args.repo, evaluator=args.evaluator, experiment=args.experiment, backend=args.backend,
                iterations=args.iterations, jobs=args.jobs, direction=args.direction,
                min_improvement=args.min_improvement, guards=tuple(map(MetricGuard.parse, args.guard)),
                budget_seconds=args.budget, step_timeout_seconds=args.step_timeout,
                container_image=args.container_image,
                case_inputs_only=args.case_inputs_only,
            )
            train = load_json(args.train_cases.read_text(encoding="utf-8-sig"))
            holdout = None
            if args.holdout_cases:
                holdout = load_json(args.holdout_cases.read_text(encoding="utf-8-sig"))
                if holdout is None:
                    raise ValueError("Holdout cases must be a non-null JSON value")
            report = Lab(args.state_dir).optimize(config, args.problem.read_text(encoding="utf-8-sig"),
                                                train, holdout)
            print(json.dumps(report, ensure_ascii=True))
            return 0 if report["status"] == "completed" else EXIT_CODES[report["status"]]
        if args.command == "run":
            result = runtime.run(Task(args.task.read_text(encoding="utf-8-sig"), args.backend,
                                      args.repo, args.permission, args.timeout))
        elif args.command == "retry":
            result = runtime.retry(args.run_id, args.timeout, allow_incomplete=args.allow_incomplete)
        else:
            result = runtime.result(args.run_id)
    except (OSError, ValueError, TypeError, sqlite3.Error, subprocess.TimeoutExpired) as error:
        print(f"phyaos: {error}", file=sys.stderr)
        return 2
    print(json.dumps(asdict(result), ensure_ascii=True))
    return 0 if args.command == "show" else EXIT_CODES[result.status]


if __name__ == "__main__":
    raise SystemExit(main())
