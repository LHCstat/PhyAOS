"""Connect the local console to PhyAOS's existing catalog and evidence stores."""

from argparse import Namespace
from hashlib import sha256
from pathlib import Path
import re
from stat import S_ISREG

from .backend_cli import run_backend_command
from .experiment_runner import load_json
from .memory import MemoryStore
from .phybench import compare_results
from .research_plan import validate_plan_controls
from .research_workflow import digest
from .runtime import now, write_json
from .skill_evolution import SkillEvolution, file_lock, valid_name


_HEX20 = re.compile(r"[0-9a-f]{20}")
_HEX32 = re.compile(r"[0-9a-f]{32}")
_HEX64 = re.compile(r"[0-9a-f]{64}")
_RECORD_BYTES = 1 << 20
_REPLAY_BYTES = 4 << 20


def _path(root, *parts):
    path = root.joinpath(*parts)
    try:
        resolved = path.resolve()
    except RuntimeError as error:
        raise ValueError("Console records cannot traverse cyclic links") from error
    if not path.is_relative_to(root) or resolved != path:
        raise ValueError("Console records must stay inside the local state directory")
    return path


def _regular(path):
    try:
        info = path.lstat()
    except FileNotFoundError:
        return False
    if not S_ISREG(info.st_mode) or info.st_nlink != 1:
        raise ValueError("Console records must be regular, unlinked files")
    return True


def _record(root, path, limit=_RECORD_BYTES):
    _path(root, *path.relative_to(root).parts)
    if not _regular(path):
        raise FileNotFoundError(path)
    with path.open("rb") as stream:
        raw = stream.read(limit + 1)
    if len(raw) > limit:
        raise ValueError("Console record exceeds its size limit")
    try:
        record = load_json(raw.decode("utf-8"), unique_keys=True)
    except RecursionError as error:
        raise ValueError("Console record exceeds its JSON nesting limit") from error
    if not isinstance(record, dict):
        raise ValueError("Expected a console record object")
    return record


def _db_exists(root, *parts):
    path = _path(root, *parts)
    exists = _regular(path)
    for extension in ("-wal", "-shm", "-journal"):
        _regular(_path(root, *parts[:-1], path.name + extension))
    return exists


def _safe_json_records(root, folder, matcher, record_name=None, *, limit=_RECORD_BYTES):
    for child in sorted(folder.iterdir(), reverse=True) if folder.exists() else ():
        key = child.name if record_name else child.stem
        if not matcher.fullmatch(key) or not record_name and child.suffix != ".json":
            continue
        try:
            yield key, _record(root, child / record_name if record_name else child, limit)
        except (OSError, ValueError):
            # CLI records can be in the process of being replaced or can be outdated.
            continue


def _text(value, name, limit, *, optional=False):
    if not isinstance(value, str) or "\0" in value or len(value) > limit:
        raise ValueError(f"{name} must contain at most {limit} characters without NUL")
    value.encode("utf-8")
    value = value.strip()
    if not optional and not value:
        raise ValueError(f"{name} is required")
    return value


def _query(query, key, *, required=False, limit=1024):
    values = query.get(key)
    if not values and not required:
        return None
    if not values or len(values) != 1:
        raise ValueError(f"Supply exactly one {key}")
    return _text(values[0], key, limit, optional=not required) or None


def _fields(body, *names):
    if not isinstance(body, dict) or body.keys() != set(names):
        raise ValueError(f"Expected exactly these fields: {', '.join(names)}")


def _project(body):
    identifier = validate_plan_controls(body.get("id"), 300, 1)["project"]
    return {"id": identifier, "name": _text(body.get("name"), "Project name", 100),
            "description": _text(body.get("description"), "Project description", 1000, optional=True)}


def _project_listing(root):
    identifiers = set()
    research = _path(root, "research")
    for run_id, state in _safe_json_records(root, research, _HEX20, "state.json"):
        checksum = state.get("plan_sha256")
        identifier = state.get("project")
        if (state.get("run_id") == run_id and isinstance(checksum, str) and _HEX64.fullmatch(checksum)
                and checksum.startswith(run_id) and isinstance(identifier, str)):
            try:
                plan = _record(root, research / run_id / "plan.json")
                if plan.get("project") == identifier and digest(plan) == checksum:
                    identifiers.add(identifier)
            except (OSError, ValueError, RecursionError):
                continue
    if _db_exists(root, "memory.sqlite3"):
        with MemoryStore(root).connection() as connection:
            identifiers.update(row["project"] for row in connection.execute("SELECT DISTINCT project FROM slots"))
    projects = {key: {"id": key, "name": key, "description": ""} for key in identifiers}
    for key, record in _safe_json_records(root, _path(root, "console", "projects"), _HEX64):
        try:
            project = _project(record)
        except ValueError:
            continue
        if sha256(project["id"].encode("ascii")).hexdigest() == key:
            projects[project["id"]] = project
    return sorted(projects.values(), key=lambda project: project["id"])


def _save_project(root, body):
    _fields(body, "id", "name", "description")
    project = _project(body)
    folder = _path(root, "console", "projects")
    key = sha256(project["id"].encode("ascii")).hexdigest()
    path = _path(root, "console", "projects", key + ".json")
    lock = _path(root, "console", "projects", key + ".lock")
    folder.mkdir(mode=0o700, parents=True, exist_ok=True)
    _regular(lock)
    with file_lock(lock, record="Console project"):
        _regular(path)
        write_json(path, project)
    return {"project": project}


def _agents():
    profiles, _ = run_backend_command(Namespace(backend_action="list", backend_id=None))
    doctor, _ = run_backend_command(Namespace(backend_action="doctor", backend_id=None))
    checks = {agent["id"]: agent for agent in doctor["backends"]}
    return [{**profile, **checks[profile["id"]]} for profile in profiles["backends"]]


def _memory_search(root, query):
    project = _query(query, "project", required=True)
    keyword = _query(query, "q")
    if not _db_exists(root, "memory.sqlite3"):
        return []
    return MemoryStore(root).search(project, keyword, limit=60)


def _skill_rows(root):
    rows = []
    containers = (("drafts", "draft.json", "draft_id"), ("evaluations", "evaluation.json", "evaluation_id"),
                  ("releases", None, "evaluation_id"))
    for folder, record_name, key in containers:
        for identifier, record in _safe_json_records(root, _path(root, "skills", folder), _HEX32, record_name):
            if (record.get(key) == identifier and isinstance(record.get("name"), str)
                    and isinstance(record.get("status"), str)):
                rows.append({"id": identifier, "name": record["name"], "status": record["status"],
                             "kind": folder, "draft_id": record.get("draft_id"),
                             "updated_at": record.get("published_at") or record.get("finished_at")
                             or record.get("started_at") or record.get("created_at")})
    cases = _path(root, "skills", "cases")
    for folder in sorted(cases.iterdir()) if cases.exists() else ():
        try:
            name = valid_name(folder.name)
            _path(root, "skills", "cases", name)
            count = sum(record.get("case_id") == identifier and record.get("name") == name
                        for identifier, record in _safe_json_records(root, folder, _HEX64))
        except (OSError, ValueError):
            continue
        if count:
            rows.append({"id": name, "name": name, "status": "captured", "kind": "cases", "case_count": count})
    return rows


def _skill_capture(root, body):
    _fields(body, "name", "evidence")
    name = valid_name(body["name"])
    evidence = _text(body["evidence"], "Failure evidence", 65536)
    identifier = sha256(f"{name}\0{evidence}".encode("utf-8")).hexdigest()
    _regular(_path(root, "skills", "cases", name, identifier + ".json"))
    record = SkillEvolution(root).capture(name, evidence)
    return {"id": record["case_id"], "name": record["name"], "status": "captured"}


def _factory(root):
    _db_exists(root, "tool-factory", "tool_registry.sqlite3")
    try:
        from .tool_factory import ToolFactory
    except ModuleNotFoundError as error:
        if error.name not in {"jsonschema", "referencing"}:
            raise
        raise ValueError('Install the tools extra with pip install -e ".[tools]"') from error
    return ToolFactory(root)


def _tool_row(tool):
    manifest = tool["manifest"]
    return {"name": manifest["name"], "description": manifest["description"], "tags": manifest.get("tags", []),
            "status": tool["status"], "version": tool.get("version"),
            "draft_id": tool["draft_id"], "evaluation_id": tool.get("evaluation_id")}


def _tools(root, query):
    if not _db_exists(root, "tool-factory", "tool_registry.sqlite3"):
        return []
    registry = _factory(root).registry
    releases = [_tool_row(tool) for tool in registry.list_tools(query)]
    from .tool_registry import _draft_row, _metadata

    with registry._connection() as connection:
        connection.execute("BEGIN")
        drafts = connection.execute(
            "SELECT id FROM drafts WHERE id NOT IN (SELECT draft_id FROM releases) ORDER BY staged_at DESC LIMIT 100"
        )
        for raw in drafts:
            draft = _tool_row(_metadata(_draft_row(connection, raw["id"])))
            searchable = " ".join((draft["name"], draft["description"], *draft["tags"])).casefold()
            if query is None or query.casefold() in searchable:
                releases.append(draft)
    return releases


def _bench_history(root):
    folder = _path(root, "console", "bench")
    reports = []
    for key, stored in _safe_json_records(root, folder, _HEX64, limit=_REPLAY_BYTES):
        report = stored.get("report")
        timestamp = stored.get("recorded_at")
        if isinstance(report, dict) and {"arms", "manifest_sha256", "comparisons", "baseline"} <= report.keys():
            try:
                if isinstance(timestamp, str) and digest(report) == key:
                    reports.append((timestamp, report))
            except (ValueError, RecursionError):
                continue
    return [report for _, report in sorted(reports, key=lambda item: item[0], reverse=True)[:10]]


def _imported_json(value):
    if isinstance(value, str):
        return load_json(value.removeprefix("\ufeff"), unique_keys=True, preserve_decimal=True)
    return value


def _bench_compare(root, body):
    _fields(body, "frozen", "results")
    frozen = _imported_json(body["frozen"])
    manifest = frozen.get("manifest") if isinstance(frozen, dict) else None
    if not isinstance(manifest, dict) or not isinstance(manifest.get("arms"), list) or not isinstance(manifest.get("tasks"), list):
        raise ValueError("Supply a frozen benchmark manifest")
    seeds = 0
    for task in manifest["tasks"]:
        if not isinstance(task, dict) or not isinstance(task.get("seeds"), list):
            raise ValueError("Every benchmark task requires a seed list")
        seeds += len(task["seeds"])
    if len(manifest["arms"]) * seeds > 500:
        raise ValueError("Console comparison is limited to 500 arm, task and seed combinations")
    report = compare_results(frozen, _imported_json(body["results"]))
    folder = _path(root, "console", "bench")
    path = _path(root, "console", "bench", digest(report) + ".json")
    folder.mkdir(mode=0o700, parents=True, exist_ok=True)
    _regular(path)
    write_json(path, {"report": report, "recorded_at": now()}, max_bytes=_REPLAY_BYTES)
    return report


def catalog_get(state_dir: Path, path: str, query: dict[str, list[str]]) -> dict | None:
    root = state_dir.resolve()
    match path:
        case "/api/projects":
            return {"projects": _project_listing(root)}
        case "/api/agents":
            return {"agents": _agents()}
        case "/api/memory":
            return {"entries": _memory_search(root, query)}
        case "/api/skills":
            return {"skills": _skill_rows(root)}
        case "/api/tools":
            return {"tools": _tools(root, _query(query, "q"))}
        case "/api/bench":
            return {"reports": _bench_history(root)}
    return None


def catalog_post(state_dir: Path, path: str, body: dict) -> dict | None:
    root = state_dir.resolve()
    match path:
        case "/api/projects":
            return _save_project(root, body)
        case "/api/memory/resolve":
            _fields(body, "project", "entry_id", "reason")
            entry_id = body["entry_id"]
            if type(entry_id) is not int or not 1 <= entry_id < 2**63:
                raise ValueError("Memory ID must be a positive integer")
            project = _text(body["project"], "Project", 1024)
            reason = _text(body["reason"], "Resolution reason", 1000)
            if not _db_exists(root, "memory.sqlite3"):
                raise ValueError("That memory ID does not exist in this project")
            return {"entry": MemoryStore(root).resolve(project, entry_id, reason)}
        case "/api/skills/capture":
            return _skill_capture(root, body)
        case "/api/tools/stage":
            _fields(body, "manifest", "source")
            if not isinstance(body["source"], str) or len(body["source"]) > 262144:
                raise ValueError("Tool source must be Python text within 256 KiB")
            row = _factory(root).stage(_imported_json(body["manifest"]), body["source"].encode("utf-8"))
            return {"tool": _tool_row(row)}
        case "/api/tools/publish":
            _fields(body, "draft_id", "evaluation_id", "reviewer", "permission")
            reviewer = _text(body["reviewer"], "Tool reviewer", 200)
            row = _factory(root).publish(body["draft_id"], body["evaluation_id"], reviewer, body["permission"])
            return {"tool": _tool_row(row)}
        case "/api/bench/compare":
            return _bench_compare(root, body)
    return None
