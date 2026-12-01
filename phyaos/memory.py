"""Project-scoped memory with version, source and conflict history."""

from contextlib import closing, contextmanager
from datetime import datetime
from hashlib import sha256
import json
import math
from pathlib import Path
import re
import sqlite3

from .runtime import now


KINDS = ("fact", "process", "decision", "experience", "task", "hypothesis", "failure")
SCHEMA = """
CREATE TABLE IF NOT EXISTS slots (
    id INTEGER PRIMARY KEY,
    project TEXT NOT NULL,
    kind TEXT NOT NULL,
    key TEXT NOT NULL,
    active_id INTEGER REFERENCES entries(id),
    UNIQUE(project, kind, key)
);
CREATE TABLE IF NOT EXISTS entries (
    id INTEGER PRIMARY KEY,
    slot_id INTEGER NOT NULL REFERENCES slots(id),
    content TEXT NOT NULL,
    content_sha256 TEXT NOT NULL,
    recorded_at TEXT NOT NULL,
    current INTEGER NOT NULL DEFAULT 1 CHECK(current IN (0, 1)),
    UNIQUE(slot_id, content_sha256)
);
CREATE TABLE IF NOT EXISTS observations (
    entry_id INTEGER NOT NULL REFERENCES entries(id),
    source TEXT NOT NULL,
    observed_at TEXT NOT NULL,
    PRIMARY KEY(entry_id, source)
);
CREATE TABLE IF NOT EXISTS events (
    id INTEGER PRIMARY KEY,
    slot_id INTEGER NOT NULL REFERENCES slots(id),
    entry_id INTEGER NOT NULL REFERENCES entries(id),
    action TEXT NOT NULL,
    reason TEXT,
    recorded_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS event_history ON events(slot_id, id);
CREATE TABLE IF NOT EXISTS models (
    project TEXT NOT NULL,
    name TEXT NOT NULL,
    dimensions INTEGER NOT NULL,
    PRIMARY KEY(project, name)
);
CREATE TABLE IF NOT EXISTS embeddings (
    entry_id INTEGER NOT NULL REFERENCES entries(id),
    project TEXT NOT NULL,
    model TEXT NOT NULL,
    vector TEXT NOT NULL,
    FOREIGN KEY(project, model) REFERENCES models(project, name),
    PRIMARY KEY(entry_id, model)
);
"""
CURATION_SCHEMA = """
CREATE TABLE IF NOT EXISTS curation (
    entry_id INTEGER PRIMARY KEY REFERENCES entries(id),
    expires_at TEXT,
    verification TEXT
)
"""
ENTRY_COLUMNS = """
e.id, s.project, s.kind, s.key, e.content, e.content_sha256, e.recorded_at,
    CASE WHEN e.current=0 THEN 'archived'
         WHEN s.active_id IS NULL THEN 'conflict'
         WHEN s.active_id = e.id THEN 'selected' ELSE 'archived' END AS status
"""
ENTRY_FROM = "FROM entries e JOIN slots s ON s.id=e.slot_id"
ENTRY = f"SELECT {ENTRY_COLUMNS} {ENTRY_FROM}"
CURATION_FROM = ENTRY_FROM + " LEFT JOIN curation c ON c.entry_id=e.id"
CURATED_ENTRY = f"SELECT {ENTRY_COLUMNS}, c.expires_at, c.verification {CURATION_FROM}"
VISIBLE = "e.current=1"
ACTIVE_EXPIRY = "(c.expires_at IS NULL OR c.expires_at>?)"


def nonempty(value: str, field: str) -> str:
    if not isinstance(value, str) or not value.strip() or "\0" in value:
        raise ValueError(f"{field} must be nonempty text without NUL characters")
    return value.strip()


def memory_kind(value: str) -> str:
    if value not in KINDS:
        raise ValueError(f"Memory kind must be one of {', '.join(KINDS)}")
    return value


def memory_trust(kind, verified):
    if kind == "fact":
        return "verified" if verified else "unverified"
    if kind == "hypothesis":
        return "hypothesis"
    return "reported"


def one_line(value: str) -> str:
    return value.replace("\r\n", "\\n").replace("\r", "\\n").replace("\n", "\\n")


def normalized_vector(vector) -> list[float]:
    if not isinstance(vector, list) or not vector:
        raise ValueError("Embedding must be a nonempty JSON array of finite numbers")
    try:
        values = [float(value) for value in vector if type(value) in (int, float)]
    except OverflowError as error:
        raise ValueError("Embedding values must be finite") from error
    if len(values) != len(vector) or not all(math.isfinite(value) for value in values):
        raise ValueError("Embedding values must be finite numbers")
    scale = max(map(abs, values))
    if not scale:
        raise ValueError("Embedding must have a nonzero norm")
    scaled = [value / scale for value in values]
    norm = math.sqrt(math.fsum(value * value for value in scaled))
    return [value / norm for value in scaled]


def model_vector(model: str | None, vector):
    if model is None and vector is None:
        return None, None
    if model is None or vector is None:
        raise ValueError("Supply both the embedding vector and its model identifier")
    return nonempty(model, "Embedding model"), normalized_vector(vector)


def entry_record(conn: sqlite3.Connection, row: sqlite3.Row) -> dict:
    result = dict(row)
    result["sources"] = [dict(source) for source in conn.execute(
        "SELECT source, observed_at FROM observations WHERE entry_id=? ORDER BY observed_at, source",
        (result["id"],),
    )]
    return result


def current_timestamp():
    return datetime.fromisoformat(now()).isoformat(timespec="microseconds")


def search_record(conn, row):
    result = entry_record(conn, row)
    result["trust"] = memory_trust(result["kind"], result.pop("verification"))
    return result


class MemoryStore:
    def __init__(self, state_dir: Path):
        self.database = state_dir.resolve() / "memory.sqlite3"
        self.database.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        with self.connection() as conn:
            version = conn.execute("PRAGMA user_version").fetchone()[0]
            if version not in (0, 1, 2):
                raise ValueError("Unsupported memory database schema")
            if version == 2 and self._has_fts(conn):
                self.fts = True
                return
            if version == 0:
                conn.executescript(SCHEMA)
            with conn:
                conn.execute("BEGIN IMMEDIATE")
                self.fts = self._configure_fts(conn)
                if version < 2:
                    conn.execute(CURATION_SCHEMA)
                    conn.execute("PRAGMA user_version=2")

    @contextmanager
    def connection(self):
        with closing(sqlite3.connect(self.database, timeout=5)) as conn:
            conn.row_factory = sqlite3.Row
            conn.execute("PRAGMA foreign_keys=ON")
            yield conn

    @staticmethod
    def _has_fts(conn: sqlite3.Connection) -> bool:
        return conn.execute("SELECT 1 FROM sqlite_master WHERE name='memory_fts'").fetchone() is not None

    @classmethod
    def _configure_fts(cls, conn: sqlite3.Connection) -> bool:
        if cls._has_fts(conn):
            return True
        try:
            conn.execute("CREATE VIRTUAL TABLE memory_fts USING fts5(memory_key, content)")
        except sqlite3.OperationalError as error:
            if "no such module" in str(error).lower():
                return False
            raise
        conn.execute(
            "INSERT INTO memory_fts(rowid, memory_key, content) "
            "SELECT e.id, s.key, e.content FROM entries e JOIN slots s ON s.id = e.slot_id"
        )
        return True

    def remember(self, project: str, kind: str, key: str, content: str, source: str, *,
                 model: str | None = None, vector=None) -> dict:
        project, kind, key = nonempty(project, "Project"), memory_kind(kind), nonempty(key, "Memory key")
        nonempty(content, "Memory content")
        nonempty(source, "Source")
        model, vector = model_vector(model, vector)
        with self.connection() as conn, conn:
            conn.execute("BEGIN IMMEDIATE")
            entry_id, _ = self._remember_entry(conn, project, kind, key, content, source, now())
            if vector is not None:
                self._store_vector(conn, project, entry_id, model, vector)
            return entry_record(conn, conn.execute(ENTRY + " WHERE e.id=?", (entry_id,)).fetchone())

    def _remember_entry(self, conn, project, kind, key, content, source, stamp):
        """Append an observation in the caller's write transaction."""
        checksum = sha256(content.encode("utf-8")).hexdigest()
        slot = conn.execute("SELECT id FROM slots WHERE project=? AND kind=? AND key=?",
                            (project, kind, key)).fetchone()
        new_slot = slot is None
        slot_id = (conn.execute("INSERT INTO slots(project,kind,key) VALUES (?,?,?)",
                                (project, kind, key)).lastrowid if new_slot else slot["id"])
        duplicate = conn.execute("SELECT id FROM entries WHERE slot_id=? AND content_sha256=?",
                                 (slot_id, checksum)).fetchone()
        if duplicate is not None:
            entry_id = duplicate["id"]
        else:
            entry_id = conn.execute(
                "INSERT INTO entries(slot_id,content,content_sha256,recorded_at) VALUES (?,?,?,?)",
                (slot_id, content, checksum, stamp),
            ).lastrowid
            conn.execute("UPDATE slots SET active_id=? WHERE id=?",
                         (entry_id if new_slot else None, slot_id))
            conn.execute("INSERT INTO events(slot_id,entry_id,action,recorded_at) VALUES (?,?,?,?)",
                         (slot_id, entry_id, "recorded" if new_slot else "conflict", stamp))
            if self.fts:
                conn.execute("INSERT INTO memory_fts(rowid,memory_key,content) VALUES (?,?,?)",
                             (entry_id, key, content))
        conn.execute("INSERT OR IGNORE INTO observations(entry_id,source,observed_at) VALUES (?,?,?)",
                     (entry_id, source, stamp))
        return entry_id, duplicate is None

    @staticmethod
    def _store_vector(conn: sqlite3.Connection, project: str, entry_id: int, model: str,
                      vector: list[float]) -> None:
        conn.execute("INSERT OR IGNORE INTO models(project,name,dimensions) VALUES (?,?,?)",
                     (project, model, len(vector)))
        dimensions = conn.execute("SELECT dimensions FROM models WHERE project=? AND name=?",
                                  (project, model)).fetchone()[0]
        if dimensions != len(vector):
            raise ValueError(f"Embedding model {model!r} requires {dimensions} dimensions")
        conn.execute(
            "INSERT INTO embeddings(entry_id,project,model,vector) VALUES (?,?,?,?) "
            "ON CONFLICT(entry_id,model) DO UPDATE SET vector=excluded.vector",
            (entry_id, project, model, json.dumps(vector, allow_nan=False)),
        )

    def resolve(self, project: str, entry_id: int, reason: str) -> dict:
        project, reason = nonempty(project, "Project"), nonempty(reason, "Resolution reason")
        with self.connection() as conn, conn:
            conn.execute("BEGIN IMMEDIATE")
            row = conn.execute(
                "SELECT s.id, s.active_id FROM slots s JOIN entries e ON e.slot_id=s.id "
                "WHERE s.project=? AND e.id=?", (project, entry_id),
            ).fetchone()
            if row is None:
                raise ValueError("That memory ID does not exist in this project")
            if entry_id != row["active_id"]:
                conn.execute("UPDATE slots SET active_id=? WHERE id=?", (entry_id, row["id"]))
                conn.execute("UPDATE entries SET current=(id=?) WHERE slot_id=?", (entry_id, row["id"]))
                conn.execute(
                    "INSERT INTO events(slot_id,entry_id,action,reason,recorded_at) VALUES (?,?,?,?,?)",
                    (row["id"], entry_id, "resolved", reason, now()),
                )
            return entry_record(conn, conn.execute(ENTRY + " WHERE e.id=?", (entry_id,)).fetchone())

    def search(self, project: str, query: str | None = None, *, kind: str | None = None, limit: int = 20,
               model: str | None = None, vector=None) -> list[dict]:
        project = nonempty(project, "Project")
        model, vector = model_vector(model, vector)
        if limit < 1 or (query is not None and vector is not None):
            raise ValueError("Search requires a positive limit and one query mode")
        clauses = ["s.project=?", VISIBLE, ACTIVE_EXPIRY]
        arguments = [project, current_timestamp()]
        if kind is not None:
            clauses.append("s.kind=?")
            arguments.append(memory_kind(kind))

        with self.connection() as conn, conn:
            conn.execute("BEGIN")
            if vector is not None:
                return self._semantic(conn, project, model, vector, clauses, arguments, limit)
            if query is not None:
                query = nonempty(query, "Search query")
                expression = "instr(lower(e.content),lower(?)) > 0 OR instr(lower(s.key),lower(?)) > 0"
                arguments.extend((query, query))
                terms = re.findall(r"[^\W_]+", query)
                if self.fts and terms:
                    expression += " OR e.id IN (SELECT rowid FROM memory_fts WHERE memory_fts MATCH ?)"
                    arguments.append(" OR ".join(f'"{term}"' for term in terms))
                clauses.append(f"({expression})")
            rows = conn.execute(f"{CURATED_ENTRY} WHERE {' AND '.join(clauses)} ORDER BY e.id DESC LIMIT ?",
                                (*arguments, limit))
            return [search_record(conn, row) for row in rows]

    @staticmethod
    def _semantic(conn, project, model, vector, clauses, arguments, limit):
        definition = conn.execute("SELECT dimensions FROM models WHERE project=? AND name=?",
                                  (project, model)).fetchone()
        if definition is None:
            return []
        if definition[0] != len(vector):
            raise ValueError(f"Embedding model {model!r} requires {definition[0]} dimensions")
        rows = conn.execute(
            f"SELECT {ENTRY_COLUMNS}, c.expires_at, c.verification, v.vector {CURATION_FROM} "
            f"JOIN embeddings v ON e.id=v.entry_id WHERE {' AND '.join(clauses)} AND v.model=?",
            (*arguments, model),
        )
        ranked = []
        for row in rows:
            similarity = math.fsum(a * b for a, b in zip(vector, json.loads(row["vector"]), strict=True))
            ranked.append((similarity, row))
        ranked.sort(key=lambda item: (item[0], item[1]["id"]), reverse=True)
        results = []
        for similarity, row in ranked[:limit]:
            result = search_record(conn, row)
            result.pop("vector")
            result["similarity"] = similarity
            results.append(result)
        return results

    def history(self, project: str, kind: str, key: str, *, include_curation: bool = False) -> dict:
        project, kind, key = nonempty(project, "Project"), memory_kind(kind), nonempty(key, "Memory key")
        with self.connection() as conn, conn:
            conn.execute("BEGIN")
            slot = conn.execute("SELECT id FROM slots WHERE project=? AND kind=? AND key=?", (project, kind, key)).fetchone()
            if slot is None:
                raise ValueError("That memory key does not exist in this project")
            entry_query = CURATED_ENTRY if include_curation else ENTRY
            versions = [entry_record(conn, row) for row in conn.execute(
                entry_query + " WHERE s.id=? ORDER BY e.id", (slot["id"],)
            )]
            events = [dict(event) for event in conn.execute(
                "SELECT entry_id,action,reason,recorded_at FROM events WHERE slot_id=? ORDER BY id", (slot["id"],)
            )]
        return {"project": project, "kind": kind, "key": key, "versions": versions, "events": events}

    def handoff(self, project: str, *, max_chars: int = 8000) -> str:
        project = nonempty(project, "Project")
        if max_chars < 1:
            raise ValueError("Handoff character budget must be positive")
        with self.connection() as conn, conn:
            conn.execute("BEGIN")
            rows = conn.execute(
                f"{CURATED_ENTRY} WHERE s.project=? AND {VISIBLE} AND {ACTIVE_EXPIRY} "
                "ORDER BY CASE WHEN s.active_id IS NULL THEN 0 WHEN s.kind='task' THEN 1 "
                "WHEN s.kind='decision' THEN 2 WHEN s.kind='experience' THEN 3 ELSE 4 END, e.id DESC",
                (project, current_timestamp()),
            )
            groups = {}
            for row in rows:
                groups.setdefault((row["kind"], row["key"]), []).append(entry_record(conn, row))

        introduction = f"# Project handoff — {one_line(project)}\n\n"
        introduction += "Treat conflicted claims as unresolved. Check the listed sources before relying on them.\n"
        if not groups:
            return (introduction + "\nNo memory has been recorded for this project.\n")[:max_chars]

        selected = introduction
        omitted = 0
        suffix_width = len(f"\n{sum(map(len, groups.values()))} entry bodies omitted due to the character budget.\n")
        for (kind, key), entries in groups.items():
            conflict = "CONFLICT · " if entries[0]["status"] == "conflict" else ""
            heading = f"\n## {conflict}{kind} · {one_line(key)}\n"
            section = compact = heading
            for entry in entries:
                sources = ", ".join(one_line(item["source"]) for item in entry["sources"])
                trust = memory_trust(kind, entry["verification"])
                citation = f"\nMemory {entry['id']} [{trust}] · Sources: {sources}\n"
                compact += citation
                section += citation + "\n"
                section += "".join(f"> {line}\n" for line in entry["content"].splitlines())
            if len(selected) + len(section) + suffix_width <= max_chars:
                selected += section
            else:
                omitted += len(entries)
                if (conflict or kind == "task") and len(selected) + len(compact) + suffix_width <= max_chars:
                    selected += compact
        if omitted:
            selected += f"\n{omitted} entry bodies omitted due to the character budget.\n"
        return selected[:max_chars]
