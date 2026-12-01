"""Command-line integration for project memory."""

from pathlib import Path

from .experiment_runner import load_json
from .memory import KINDS, MemoryStore


def add_memory_commands(commands) -> None:
    memory = commands.add_parser("memory", help="store and retrieve project memory")
    actions = memory.add_subparsers(dest="memory_command", required=True)

    record = actions.add_parser("record", help="record a sourced observation")
    record.add_argument("project")
    record.add_argument("kind", choices=KINDS)
    record.add_argument("key")
    record.add_argument("file", type=Path)
    record.add_argument("--source", required=True)
    record.add_argument("--model", help="embedding model or version identifier")
    record.add_argument("--vector", type=Path, help="JSON embedding vector file")

    search = actions.add_parser("search", help="query selected and conflicted observations")
    search.add_argument("project")
    search.add_argument("--kind", choices=KINDS)
    search.add_argument("--limit", type=int, default=20)
    queries = search.add_mutually_exclusive_group()
    queries.add_argument("--query")
    queries.add_argument("--vector", type=Path, help="JSON query vector file")
    search.add_argument("--model", help="embedding model or version identifier")

    history = actions.add_parser("history", help="inspect versions, sources and resolution events")
    history.add_argument("project")
    history.add_argument("kind", choices=KINDS)
    history.add_argument("key")

    resolve = actions.add_parser("resolve", help="select one memory version with an explanation")
    resolve.add_argument("project")
    resolve.add_argument("entry_id", type=int)
    resolve.add_argument("--reason", required=True)

    handoff = actions.add_parser("handoff", help="export current project context as Markdown")
    handoff.add_argument("project")
    handoff.add_argument("--max-chars", type=int, default=8000)
    handoff.add_argument("--output", type=Path, help="write to a new UTF-8 Markdown file")

    recall = actions.add_parser("recall", help="retrieve bounded context with reviewed, conflicted and stale states")
    recall.add_argument("project")
    recall.add_argument("--query")
    recall.add_argument("--limit", type=int, default=12, help="maximum number of matching memory slots")
    recall.add_argument("--max-chars", type=int, default=4000)
    recall.add_argument("--as-of", help="time-zone-aware timestamp for expiration checks")
    recall.add_argument("--format", choices=("markdown", "json"), default="markdown")

    ingest = actions.add_parser("ingest-run", help="record explicitly sourced memory candidates from a run")
    ingest.add_argument("project")
    ingest.add_argument("run_id")
    ingest.add_argument("file", type=Path, help="JSON array of memory candidates")

    review = actions.add_parser("verify-fact", help="record an explicit review of a selected fact")
    review.add_argument("project")
    review.add_argument("entry_id", type=int)
    review.add_argument("--reviewer", required=True)
    review.add_argument("--source", required=True)
    review.add_argument("--reason", required=True)

    inspect = actions.add_parser("inspect", help="read the versions, trust, staleness and events of a memory slot")
    inspect.add_argument("project")
    inspect.add_argument("kind", choices=KINDS)
    inspect.add_argument("key")
    inspect.add_argument("--as-of", help="time-zone-aware timestamp for expiration checks")


def read_vector(path: Path | None):
    if path is None:
        return None
    vector = load_json(path.read_text(encoding="utf-8-sig"))
    if not isinstance(vector, list):
        raise ValueError("Embedding vector file must contain a JSON array")
    return vector


def run_memory_command(args):
    if args.memory_command in {"recall", "ingest-run", "verify-fact", "inspect"}:
        from .memory_service import MemoryService

        service = MemoryService(args.state_dir)
        if args.memory_command == "recall":
            report = service.context(args.project, args.query, limit=args.limit, max_chars=args.max_chars,
                                     as_of=args.as_of)
            return report if args.format == "json" else report["markdown"]
        if args.memory_command == "ingest-run":
            candidates = load_json(args.file.read_text(encoding="utf-8-sig"), unique_keys=True)
            return service.ingest_run(args.project, args.run_id, candidates)
        if args.memory_command == "verify-fact":
            return service.verify_fact(args.project, args.entry_id, reviewer=args.reviewer,
                                       source=args.source, reason=args.reason)
        return service.inspect(args.project, args.kind, args.key, as_of=args.as_of)

    store = MemoryStore(args.state_dir)
    if args.memory_command == "record":
        content = args.file.read_text(encoding="utf-8-sig")
        return store.remember(args.project, args.kind, args.key, content, args.source,
                              model=args.model, vector=read_vector(args.vector))
    if args.memory_command == "search":
        return store.search(args.project, args.query, kind=args.kind, limit=args.limit,
                            model=args.model, vector=read_vector(args.vector))
    if args.memory_command == "history":
        return store.history(args.project, args.kind, args.key)
    if args.memory_command == "resolve":
        return store.resolve(args.project, args.entry_id, args.reason)
    report = store.handoff(args.project, max_chars=args.max_chars)
    if args.output:
        with args.output.open("x", encoding="utf-8", newline="\n") as destination:
            destination.write(report)
        return {"output": str(args.output.resolve()), "characters": len(report)}
    return report
