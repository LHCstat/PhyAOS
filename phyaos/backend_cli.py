"""Offline CLI views of backend capability and installation information."""

from .backend_capabilities import CAPABILITY_NAMES, backend_candidates, backend_report
from .backends import ADAPTERS
from .runtime import PERMISSIONS, find_on_path


def add_backend_commands(commands) -> None:
    backend = commands.add_parser("backend", help="inspect provider adapter capabilities offline")
    action = backend.add_subparsers(dest="backend_action", required=True)
    action.add_parser("list", help="list configured adapters and their capability evidence")
    show = action.add_parser("show", help="show evidence for one adapter")
    show.add_argument("backend_id", choices=ADAPTERS)
    doctor = action.add_parser("doctor", help="check whether the CLI executables are on PATH")
    doctor.add_argument("backend_id", nargs="?", choices=ADAPTERS)
    candidates = action.add_parser("candidates", help="filter allowed adapters by capability and permission")
    candidates.add_argument("--require", action="append", choices=CAPABILITY_NAMES, default=[])
    candidates.add_argument("--allow", action="append", choices=ADAPTERS)
    candidates.add_argument("--permission", choices=PERMISSIONS, default="read-only")
    candidates.add_argument("--allow-conditional", action="store_true")


def run_backend_command(args) -> tuple[dict, int]:
    if args.backend_action == "candidates":
        candidates = backend_candidates(args.require, allowed=args.allow, permission=args.permission,
                                        allow_conditional=args.allow_conditional)
        return {"schema_version": 1, "candidates": list(candidates)}, 0
    if args.backend_action == "doctor":
        checks = []
        for name in ADAPTERS if args.backend_id is None else (args.backend_id,):
            executable = ADAPTERS[name].executable
            checks.append({"id": name, "executable": executable,
                           "status": "found" if find_on_path(executable) else "unavailable",
                           "version": None, "authentication": "not_checked"})
        exit_code = 0 if all(check["status"] == "found" for check in checks) else 3
        return {"schema_version": 1, "check": "executable_lookup", "backends": checks}, exit_code
    return backend_report(getattr(args, "backend_id", None)), 0
