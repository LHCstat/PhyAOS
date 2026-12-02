"""Store tool drafts, evaluation evidence, and explicitly reviewed releases."""

from contextlib import closing, contextmanager
from hashlib import sha256
import json
from pathlib import Path
import re
import sqlite3
from uuid import uuid4

from .runtime import now
from .tool_contract import TOOL_PERMISSION, parse_manifest


SCHEMA = """
CREATE TABLE IF NOT EXISTS drafts (
    id TEXT PRIMARY KEY,
    manifest TEXT NOT NULL,
    source BLOB NOT NULL,
    source_sha256 TEXT NOT NULL,
    contract_sha256 TEXT NOT NULL,
    schema_sha256 TEXT NOT NULL,
    origin TEXT NOT NULL,
    agent_run_id TEXT,
    staged_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS evaluations (
    sequence INTEGER PRIMARY KEY,
    id TEXT NOT NULL UNIQUE,
    draft_id TEXT NOT NULL REFERENCES drafts(id),
    status TEXT NOT NULL CHECK(status IN ('qualified', 'rejected')),
    report TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS evaluations_by_draft ON evaluations(draft_id, sequence DESC);
CREATE TABLE IF NOT EXISTS releases (
    name TEXT NOT NULL,
    version INTEGER NOT NULL CHECK(version > 0),
    draft_id TEXT NOT NULL UNIQUE REFERENCES drafts(id),
    evaluation_id TEXT NOT NULL REFERENCES evaluations(id),
    source_sha256 TEXT NOT NULL,
    schema_sha256 TEXT NOT NULL,
    reviewer TEXT NOT NULL,
    permission TEXT NOT NULL,
    published_at TEXT NOT NULL,
    search_text TEXT NOT NULL,
    PRIMARY KEY(name, version),
    UNIQUE(source_sha256, schema_sha256)
);
"""

DRAFT_COLUMNS = """
d.id AS draft_id, d.manifest, d.source_sha256, d.contract_sha256,
d.schema_sha256, d.origin, d.agent_run_id, d.staged_at
"""
RELEASE_COLUMNS = f"""
{DRAFT_COLUMNS}, r.name, r.version, r.evaluation_id, r.reviewer, r.permission,
r.published_at, e.report AS evaluation
"""
RELEASE_FROM = """
FROM releases r
JOIN drafts d ON d.id = r.draft_id
JOIN evaluations e ON e.id = r.evaluation_id
"""
SHA256 = re.compile(r"[0-9a-f]{64}")
IMAGE_ID = re.compile(r"sha256:[0-9a-f]{64}")


def _text(value: object, field: str) -> str:
    if not isinstance(value, str) or not value.strip() or "\0" in value:
        raise ValueError(f"{field} must be nonempty text without NUL characters")
    return value.strip()


def _json(value: object) -> str:
    try:
        return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False)
    except (TypeError, ValueError, RecursionError) as error:
        raise ValueError("Tool registry metadata must be JSON") from error


def _draft_row(conn: sqlite3.Connection, draft_id: str, *, source: bool = False) -> sqlite3.Row:
    source_column = ", d.source" if source else ""
    row = conn.execute(f"""
        SELECT {DRAFT_COLUMNS}, e.id AS evaluation_id, r.version,
               CASE WHEN r.version IS NOT NULL THEN 'published'
                    ELSE COALESCE(e.status, 'draft') END AS status {source_column}
        FROM drafts d
        LEFT JOIN evaluations e ON e.sequence = (
            SELECT sequence FROM evaluations WHERE draft_id = d.id ORDER BY sequence DESC LIMIT 1
        )
        LEFT JOIN releases r ON r.draft_id = d.id
        WHERE d.id = ?
    """, (_text(draft_id, "Draft ID"),)).fetchone()
    if row is None:
        raise ValueError(f"Unknown tool draft {draft_id!r}")
    return row


def _metadata(row: sqlite3.Row) -> dict:
    metadata = dict(row)
    metadata.pop("source", None)
    metadata["manifest"] = json.loads(metadata["manifest"])
    return metadata


def _release_metadata(row: sqlite3.Row) -> dict:
    metadata = _metadata(row)
    report = json.loads(metadata["evaluation"])
    if not isinstance(report, dict) or not {"image_id", "cases_sha256"} <= report.keys():
        raise ValueError("Published tool has invalid evaluation evidence")
    metadata.update(status="published", evaluation=report, image_id=report["image_id"],
                    cases_sha256=report["cases_sha256"])
    return metadata


def _validate_release_snapshot(release: dict, source: bytes) -> None:
    report = release["evaluation"]
    if (not release.pop("approval_matches") or release["permission"] != TOOL_PERMISSION
            or report.get("status") != "qualified" or report.get("draft_id") != release["draft_id"]
            or report.get("evaluation_id") != release["evaluation_id"]):
        raise ValueError("Published tool approval does not match its evaluation")

    if not isinstance(source, bytes) or not source:
        raise ValueError("Published tool source must be nonempty bytes")
    source_digest = sha256(source).hexdigest()
    if source_digest != release["source_sha256"] or source_digest != report.get("source_sha256"):
        raise ValueError("Published tool source does not match the approved SHA-256")

    manifest = release["manifest"]
    contract_digest = sha256(_json(manifest).encode("utf-8")).hexdigest()
    if contract_digest != release["contract_sha256"] or contract_digest != report.get("contract_sha256"):
        raise ValueError("Published tool manifest does not match the approved SHA-256")
    if (not isinstance(manifest, dict) or manifest.get("name") != release["name"]
            or manifest.get("permissions") != [TOOL_PERMISSION]
            or not {"input_schema", "output_schema"} <= manifest.keys()):
        raise ValueError("Published tool manifest does not match its release")
    schemas = _json([manifest["input_schema"], manifest["output_schema"]])
    if sha256(schemas.encode("utf-8")).hexdigest() != release["schema_sha256"]:
        raise ValueError("Published tool manifest schemas do not match the approved SHA-256")

    for field, pattern in (("image_id", IMAGE_ID), ("cases_sha256", SHA256)):
        value = release[field]
        if not isinstance(value, str) or not pattern.fullmatch(value):
            raise ValueError(f"Published tool evaluation {field} must be an immutable SHA-256 digest")


def _validate_report(report: dict, draft: sqlite3.Row) -> None:
    status = report.get("status")
    if status not in ("qualified", "rejected"):
        raise ValueError("Evaluation status must be qualified or rejected")
    for field in ("source_sha256", "contract_sha256"):
        if report.get(field) != draft[field]:
            raise ValueError(f"Evaluation {field} does not match the staged draft")
    for field, pattern in (("image_id", IMAGE_ID), ("cases_sha256", SHA256)):
        value = report.get(field)
        if not isinstance(value, str) or not pattern.fullmatch(value):
            raise ValueError(f"Evaluation {field} must be an immutable SHA-256 digest")

    checks = report.get("checks")
    if not isinstance(checks, list):
        raise ValueError("Evaluation checks must be a JSON array")
    identifiers, splits = set(), set()
    for check in checks:
        if not isinstance(check, dict) or type(check.get("passed")) is not bool:
            raise ValueError("Each evaluation check must report a Boolean pass result")
        identifier = _text(check.get("id"), "Evaluation check ID")
        split = check.get("split")
        if identifier in identifiers or split not in ("train", "holdout"):
            raise ValueError("Evaluation checks require unique IDs and train or holdout splits")
        identifiers.add(identifier)
        splits.add(split)
    if splits != {"train", "holdout"}:
        raise ValueError("Evaluation must include both train and holdout checks")
    if status == "qualified" and not all(check["passed"] for check in checks):
        raise ValueError("A qualified evaluation must pass every check")


class ToolRegistry:
    def __init__(self, directory: Path):
        self.database = Path(directory).resolve() / "tool_registry.sqlite3"
        self.database.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        with self._connection() as conn:
            version = conn.execute("PRAGMA user_version").fetchone()[0]
            if version not in (0, 1):
                raise ValueError("Unsupported tool registry schema")
            if version == 0:
                conn.executescript("BEGIN IMMEDIATE;" + SCHEMA + "PRAGMA user_version=1; COMMIT;")

    @contextmanager
    def _connection(self):
        with closing(sqlite3.connect(self.database, timeout=5)) as conn:
            conn.row_factory = sqlite3.Row
            conn.execute("PRAGMA foreign_keys=ON")
            yield conn

    def stage(self, manifest: dict, source: bytes, *, origin: str = "manual",
              agent_run_id: str | None = None) -> dict:
        manifest = parse_manifest(manifest)
        if not isinstance(source, bytes) or not source:
            raise ValueError("Tool source must be nonempty bytes")
        origin = _text(origin, "Tool origin")
        if agent_run_id is not None:
            agent_run_id = _text(agent_run_id, "Agent run ID")
        contract = _json(manifest)
        schemas = _json([manifest["input_schema"], manifest["output_schema"]])
        draft_id = uuid4().hex
        with self._connection() as conn, conn:
            conn.execute("""
                INSERT INTO drafts(id, manifest, source, source_sha256, contract_sha256,
                                   schema_sha256, origin, agent_run_id, staged_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            """, (draft_id, contract, source, sha256(source).hexdigest(),
                  sha256(contract.encode("utf-8")).hexdigest(), sha256(schemas.encode("utf-8")).hexdigest(),
                  origin, agent_run_id, now()))
            return _metadata(_draft_row(conn, draft_id))

    def get_draft(self, draft_id: str) -> tuple[dict, bytes]:
        with self._connection() as conn:
            row = _draft_row(conn, draft_id, source=True)
            return _metadata(row), row["source"]

    def add_evaluation(self, draft_id: str, report: dict) -> dict:
        if not isinstance(report, dict):
            raise ValueError("Evaluation report must be a JSON object")
        report_json = _json({**report, "evaluation_id": uuid4().hex, "draft_id": draft_id,
                             "evaluated_at": now()})
        report = json.loads(report_json)
        with self._connection() as conn, conn:
            conn.execute("BEGIN IMMEDIATE")
            draft = _draft_row(conn, draft_id)
            if draft["status"] == "published":
                raise ValueError("A published tool draft cannot be reevaluated")
            _validate_report(report, draft)
            conn.execute("INSERT INTO evaluations(id, draft_id, status, report) VALUES (?, ?, ?, ?)",
                         (report["evaluation_id"], draft["draft_id"], report["status"], report_json))
        return report

    def publish(self, draft_id: str, evaluation_id: str, reviewer: str, permission: str) -> dict:
        reviewer = _text(reviewer, "Tool reviewer")
        evaluation_id = _text(evaluation_id, "Evaluation ID")
        if permission != TOOL_PERMISSION:
            raise ValueError(f"Publication requires explicit approval of {TOOL_PERMISSION!r}")

        with self._connection() as conn, conn:
            conn.execute("BEGIN IMMEDIATE")
            draft = _draft_row(conn, draft_id)
            if draft["status"] == "published":
                raise ValueError("Tool draft is already published")
            if draft["status"] != "qualified" or draft["evaluation_id"] != evaluation_id:
                raise ValueError("Publication requires the draft's latest qualified evaluation")
            digests = (draft["source_sha256"], draft["schema_sha256"])
            duplicate = conn.execute("SELECT name, version FROM releases WHERE source_sha256=? AND schema_sha256=?",
                                     digests).fetchone()
            if duplicate is not None:
                raise ValueError(f"Exact source and schemas already published as {duplicate['name']} v{duplicate['version']}")
            manifest = json.loads(draft["manifest"])
            name = manifest["name"]
            version = conn.execute("SELECT COALESCE(MAX(version), 0) + 1 FROM releases WHERE name=?",
                                   (name,)).fetchone()[0]
            search_text = "\n".join([name, manifest["description"], *manifest.get("tags", [])]).casefold()
            conn.execute("""
                INSERT INTO releases(name, version, draft_id, evaluation_id, source_sha256, schema_sha256,
                                     reviewer, permission, published_at, search_text)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """, (name, version, draft["draft_id"], evaluation_id, *digests, reviewer, permission, now(), search_text))
            row = conn.execute(f"SELECT {RELEASE_COLUMNS} {RELEASE_FROM} WHERE r.name=? AND r.version=?",
                               (name, version)).fetchone()
            return _release_metadata(row)

    def get_tool(self, name: str, version: int | None = None) -> tuple[dict, bytes]:
        name = _text(name, "Tool name")
        if version is not None and (type(version) is not int or not 1 <= version < 2**63):
            raise ValueError("Tool version must be a positive integer")
        with self._connection() as conn:
            row = conn.execute(f"""
                SELECT {RELEASE_COLUMNS}, d.source,
                       (r.source_sha256 = d.source_sha256 AND r.schema_sha256 = d.schema_sha256
                        AND e.draft_id = r.draft_id AND e.status = 'qualified') AS approval_matches
                {RELEASE_FROM}
                WHERE r.name=? AND (? IS NULL OR r.version=?)
                ORDER BY r.version DESC LIMIT 1
            """, (name, version, version)).fetchone()
            if row is None:
                raise ValueError(f"Unknown published tool or version for {name!r}")
            release, source = _release_metadata(row), row["source"]
            _validate_release_snapshot(release, source)
            return release, source

    def list_tools(self, query: str | None = None) -> list[dict]:
        if query is not None and (not isinstance(query, str) or "\0" in query):
            raise ValueError("Tool search must be text without NUL characters")
        query = "" if query is None else query.strip().casefold()
        with self._connection() as conn:
            rows = conn.execute(f"""
                SELECT {RELEASE_COLUMNS} {RELEASE_FROM}
                WHERE instr(r.search_text, ?) > 0 ORDER BY r.name, r.version DESC
            """, (query,))
            return [_release_metadata(row) for row in rows]
