"""PhyAOS command-line entry point."""

import argparse
from dataclasses import asdict
import json
from pathlib import Path
import subprocess
import sys

from . import __version__
from .autoresearch import Lab, LabConfig, load_json
from .backends import ADAPTERS
from .runtime import PERMISSIONS, Runtime, Task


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
    optimize.add_argument("--iterations", type=int, default=3)
    optimize.add_argument("--direction", choices=("min", "max"), default="min")
    optimize.add_argument("--min-improvement", type=float, default=0)
    optimize.add_argument("--budget", type=float, default=300, help="overall wall-clock budget in seconds")
    optimize.add_argument("--step-timeout", type=float, default=90, help="per-process limit in seconds")
    optimize.add_argument("--trust-local-code", action="store_true",
                          help="allow local execution of candidate Python and evaluate.py")

    args = parser.parse_args(argv)
    runtime = Runtime(args.state_dir)
    try:
        if args.command == "optimize":
            if not args.trust_local_code:
                parser.error("optimize requires --trust-local-code for local Python execution")
            config = LabConfig(
                repo=args.repo, evaluator=args.evaluator, experiment=args.experiment, backend=args.backend,
                iterations=args.iterations, direction=args.direction, min_improvement=args.min_improvement,
                budget_seconds=args.budget, step_timeout_seconds=args.step_timeout,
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
    except (OSError, ValueError, TypeError, subprocess.TimeoutExpired) as error:
        print(f"phyaos: {error}", file=sys.stderr)
        return 2
    print(json.dumps(asdict(result), ensure_ascii=True))
    return 0 if args.command == "show" else EXIT_CODES[result.status]


if __name__ == "__main__":
    raise SystemExit(main())
