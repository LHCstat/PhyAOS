"""PhyAOS command-line entry point."""

import argparse
from dataclasses import asdict
import json
from pathlib import Path
import subprocess
import sys

from . import __version__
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

    args = parser.parse_args(argv)
    runtime = Runtime(args.state_dir)
    try:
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
