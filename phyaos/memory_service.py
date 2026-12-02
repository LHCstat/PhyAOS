"""Curate sourced run observations and prepare bounded project context."""

from datetime import datetime, timezone
import json
from pathlib import Path
import re

from .memory import (
    ACTIVE_EXPIRY, CURATED_ENTRY, CURATION_FROM, VISIBLE, MemoryStore,
    entry_record, memory_kind, memory_trust, nonempty, one_line,
)


MAX_CANDIDATES = 64
MAX_CONTENT_CHARS = 3000
MAX_CONTEXT_SLOTS = 64
MAX_CONTEXT_CHARS = 32_000
CANDIDATE_FIELDS = {"kind", "key", "content", "source", "expires_at"}
CJK_RUN = re.compile(r"[\u3400-\u9fff]+")


def _bounded_text(value, name, maximum):
    text = nonempty(value, name)
    if len(text) > maximum:
        raise ValueError(f"{name} exceeds {maximum} characters")
    try:
        text.encode("utf-8")
    except UnicodeEncodeError as error:
        raise ValueError(f"{name} must contain valid Unicode text") from error
    return text


def _utc_timestamp(value, field):
    if not isinstance(value, str) or "T" not in value:
        raise ValueError(f"{field} must be an ISO-8601 timestamp with a time zone")
    try:
        stamp = datetime.fromisoformat(value)
        if stamp.utcoffset() is not None:
            return stamp.astimezone(timezone.utc).isoformat(timespec="microseconds")
    except (ValueError, OverflowError):
        pass
    raise ValueError(f"{field} must be an ISO-8601 timestamp with a time zone")


def _now():
    return datetime.now(timezone.utc).isoformat(timespec="microseconds")


def _candidate(payload, run_id):
    if not isinstance(payload, dict):
        raise ValueError("Each memory candidate must be an object")
    unexpected = payload.keys() - CANDIDATE_FIELDS
    if unexpected:
        raise ValueError(f"Unsupported memory candidate fields: {', '.join(sorted(map(str, unexpected)))}")
    kind = memory_kind(payload.get("kind"))
    key = _bounded_text(payload.get("key"), "candidate key", 160)
    content = _bounded_text(payload.get("content"), "candidate content", MAX_CONTENT_CHARS)
    content = content.replace("\r\n", "\n").replace("\r", "\n")
    source = _bounded_text(payload.get("source"), "candidate source", 512)
    expiry = payload.get("expires_at")
    expires_at = _utc_timestamp(expiry, "expires_at") if expiry is not None else None
    return kind, key, content, f"run:{run_id}#{source}", expires_at


def prepare_run_candidates(run_id, candidates):
    """Validate a sourced batch before opening a memory write transaction."""
    run_id = _bounded_text(run_id, "run ID", 200)
    if any(mark in run_id for mark in "#\r\n"):
        raise ValueError("run ID cannot contain a hash or newline")
    if not isinstance(candidates, list) or len(candidates) > MAX_CANDIDATES:
        raise ValueError(f"Run memory candidates must be an array of at most {MAX_CANDIDATES} items")
    return run_id, [_candidate(item, run_id) for item in candidates]


def _curated(row, as_of):
    result = dict(row)
    result["verification"] = json.loads(row["verification"]) if row["verification"] else None
    expiry = row["expires_at"]
    result["stale"] = expiry is not None and expiry <= as_of
    result["trust"] = memory_trust(row["kind"], result["verification"])
    return result


def _relevance(query):
    if query is None:
        return lambda key, content: 1
    phrase = _bounded_text(query, "memory query", 1024).casefold()
    tokens = set(re.findall(r"[^\W_]+", phrase))
    for segment in CJK_RUN.findall(phrase):
        tokens.update(segment[index:index + 2] for index in range(len(segment) - 1))

    def score(key, content):
        key, content = key.casefold(), content.casefold()
        return (8 * (phrase in key) + 4 * (phrase in content)
                + sum(2 * (term in key) + (term in content) for term in tokens))

    return score


def _markdown_context(project, groups, max_chars, stale, extra_slots):
    intro = f"# Project memory — {one_line(project)}\n\n"
    intro += "Review conflicts and sources before using these observations.\n"
    notices = []
    if stale:
        notices.append(f"{stale} expired memory entries omitted.")
    if extra_slots:
        notices.append("More matching memory slots exist.")
    if notices:
        intro += "\n" + " ".join(notices) + "\n"
    if not groups:
        return (intro + "\nNo current memory matched.\n")[:max_chars], [], 0

    remaining = max_chars - len(intro)
    suffix_width = len(f"\n{sum(map(len, groups))} memory bodies omitted due to the character budget.\n")
    markdown, included = [intro], []
    omitted = 0
    for group in groups:
        first = group[0]
        conflict = "CONFLICT · " if first["status"] == "conflict" else ""
        heading = f"\n## {conflict}{first['kind']} · {one_line(first['key'])}\n"
        compact, full = [heading], [heading]
        for row in group:
            sources = ", ".join(one_line(item["source"]) for item in row["sources"])
            citation = f"\nMemory {row['id']} [{row['trust']}] · Sources: {sources}\n"
            compact.append(citation)
            full.append(citation + "\n" + "".join(f"> {line}\n" for line in row["content"].splitlines()))
        section = "".join(full)
        if len(section) + suffix_width <= remaining:
            markdown.append(section)
            remaining -= len(section)
            included.extend(group)
            continue
        omitted += len(group)
        section = "".join(compact)
        if len(section) + suffix_width <= remaining:
            markdown.append(section)
            remaining -= len(section)
            included.extend({**row, "content": None} for row in group)
    if omitted:
        markdown.append(f"\n{omitted} memory bodies omitted due to the character budget.\n")
    return "".join(markdown)[:max_chars], included, omitted


class MemoryService:
    def __init__(self, state_dir: Path):
        self.store = MemoryStore(state_dir)

    def ingest_run(self, project: str, run_id: str, candidates: list[dict], *, before_commit=None) -> dict:
        """Store an explicit batch atomically and allow cancellation before committing."""
        project = nonempty(project, "Project")
        run_id, prepared = prepare_run_candidates(run_id, candidates)
        stamp = _now()
        identifiers, recorded = [], 0
        with self.store.connection() as conn, conn:
            conn.execute("BEGIN IMMEDIATE")
            for kind, key, content, source, expiry in prepared:
                entry_id, new = self.store._remember_entry(conn, project, kind, key, content, source, stamp)
                if new and expiry is not None:
                    conn.execute("INSERT INTO curation(entry_id,expires_at) VALUES(?,?)", (entry_id, expiry))
                identifiers.append(entry_id)
                recorded += int(new)
            entries = [_curated(entry_record(conn, conn.execute(CURATED_ENTRY + " WHERE e.id=?", (entry_id,)).fetchone()), stamp)
                       for entry_id in dict.fromkeys(identifiers)]
            if before_commit is not None:
                before_commit()
        return {"project": project, "run_id": run_id, "recorded": recorded,
                "duplicates": len(prepared) - recorded, "entries": entries}

    def context(self, project: str, query: str | None = None, *, limit: int = 12,
                max_chars: int = 4000, as_of: str | None = None) -> dict:
        """Rank current memory slots and render whole conflict groups within the budget."""
        project = nonempty(project, "Project")
        if type(limit) is not int or not 1 <= limit <= MAX_CONTEXT_SLOTS:
            raise ValueError(f"Memory context limit must be between 1 and {MAX_CONTEXT_SLOTS}")
        if type(max_chars) is not int or not 1 <= max_chars <= MAX_CONTEXT_CHARS:
            raise ValueError(f"Memory context character budget must be between 1 and {MAX_CONTEXT_CHARS}")
        stamp = _now() if as_of is None else _utc_timestamp(as_of, "as_of")
        score = _relevance(query)
        with self.store.connection() as conn, conn:
            conn.execute("BEGIN")
            conn.create_function("memory_relevance", 2, score, deterministic=True)
            stale = conn.execute(f"SELECT count(*) {CURATION_FROM} WHERE s.project=? AND {VISIBLE} AND c.expires_at<=?",
                                 (project, stamp)).fetchone()[0]
            slots = conn.execute(
                f"SELECT s.id, max(memory_relevance(s.key,e.content)) AS relevance {CURATION_FROM} "
                f"WHERE s.project=? AND {VISIBLE} AND {ACTIVE_EXPIRY} GROUP BY s.id HAVING relevance>0 "
                "ORDER BY relevance DESC, min(CASE WHEN s.active_id IS NULL THEN 0 WHEN s.kind='task' THEN 1 "
                "WHEN s.kind='decision' THEN 2 ELSE 3 END), max(e.id) DESC LIMIT ?",
                (project, stamp, limit + 1),
            ).fetchall()
            groups = [
                [_curated(entry_record(conn, row), stamp) for row in conn.execute(
                    f"{CURATED_ENTRY} WHERE e.slot_id=? AND {VISIBLE} AND {ACTIVE_EXPIRY} ORDER BY e.id",
                    (slot["id"], stamp),
                )]
                for slot in slots[:limit]
            ]
        extra_slots = len(slots) > limit
        markdown, included, omitted = _markdown_context(project, groups, max_chars, stale, extra_slots)
        return {"project": project, "markdown": markdown, "entries": included, "stale_entries": stale,
                "omitted_bodies": omitted, "more_matching_slots": extra_slots}

    def inspect(self, project: str, kind: str, key: str, *, as_of: str | None = None) -> dict:
        stamp = _now() if as_of is None else _utc_timestamp(as_of, "as_of")
        report = self.store.history(project, kind, key, include_curation=True)
        report["versions"] = [_curated(row, stamp) for row in report["versions"]]
        for event in report["events"]:
            if event["action"] == "verified":
                event["verification"] = json.loads(event["reason"])
                event["reason"] = event["verification"]["reason"]
        return report

    def verify_fact(self, project: str, entry_id: int, *, reviewer: str, source: str, reason: str) -> dict:
        """Record a manual review of an explicitly selected fact and retain its evidence."""
        project = nonempty(project, "Project")
        if type(entry_id) is not int or entry_id < 1:
            raise ValueError("Memory ID must be a positive integer")
        stamp = _now()
        verification = {"reviewer": _bounded_text(reviewer, "reviewer", 200),
                        "source": _bounded_text(source, "verification source", 512),
                        "reason": _bounded_text(reason, "verification reason", 1000), "verified_at": stamp}
        with self.store.connection() as conn, conn:
            conn.execute("BEGIN IMMEDIATE")
            row = conn.execute(CURATED_ENTRY + " WHERE s.project=? AND e.id=?", (project, entry_id)).fetchone()
            if row is None or row["status"] != "selected" or row["kind"] != "fact":
                raise ValueError("Verification requires a selected fact from this project")
            selected = _curated(row, stamp)
            if selected["stale"]:
                raise ValueError("Verification requires a current, unexpired fact")
            payload = json.dumps(verification, ensure_ascii=True)
            conn.execute("INSERT INTO curation(entry_id,verification) VALUES(?,?) "
                         "ON CONFLICT(entry_id) DO UPDATE SET verification=excluded.verification", (entry_id, payload))
            conn.execute("INSERT INTO events(slot_id,entry_id,action,reason,recorded_at) "
                         "SELECT slot_id,id,'verified',?,? FROM entries WHERE id=?", (payload, stamp, entry_id))
            conn.execute("INSERT OR IGNORE INTO observations(entry_id,source,observed_at) VALUES(?,?,?)",
                         (entry_id, f"review:{verification['reviewer']}#{verification['source']}", stamp))
            reviewed = conn.execute(CURATED_ENTRY + " WHERE e.id=?", (entry_id,)).fetchone()
            return _curated(entry_record(conn, reviewed), stamp)
