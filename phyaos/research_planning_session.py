"""Persist a bounded sequence of independently reviewed planning handoffs."""

from pathlib import Path
from time import time_ns

from .experiment_runner import load_json
from .research_plan import MAX_PLAN_BYTES
from .research_planning import _verify_request, revise_planning_request
from .research_workflow import digest
from .runtime import MAX_TIMEOUT_SECONDS, write_json
from .skill_evolution import file_lock


_NS_PER_SECOND = 1_000_000_000
_MAX_SESSION_BYTES = MAX_PLAN_BYTES + 4096
_SESSION_FIELDS = {
    "schema_version", "initial_request_sha256", "current_request_sha256",
    "started_unix_ns", "deadline_unix_ns", "last_observed_unix_ns",
    "max_rounds", "completed_rounds", "last_revision",
}


def _session_paths(path):
    if path.name in ("", ".", ".."):
        raise ValueError("Provide a planning session filename")
    session = path.parent.resolve(strict=True) / path.name
    lock = session.with_name(f".{session.name}.lock")
    if any(target.resolve() != target for target in (session, lock)):
        raise ValueError("Planning session and lock must be local files in their selected directory")
    return session, lock


def _read_session(path):
    with path.open("rb") as stream:
        payload = stream.read(_MAX_SESSION_BYTES + 1)
    if len(payload) > _MAX_SESSION_BYTES:
        raise ValueError("Planning session exceeds its byte limit")
    session = load_json(payload.decode("utf-8"), unique_keys=True)
    if not isinstance(session, dict) or session.keys() != _SESSION_FIELDS | {"session_sha256"}:
        raise ValueError("Invalid planning session fields")
    expected = session.pop("session_sha256")
    if digest(session) != expected or type(session["schema_version"]) is not int or session["schema_version"] != 1:
        raise ValueError("Planning session checksum or version is invalid")
    return session


def _write_session(path, session):
    write_json(path, {**session, "session_sha256": digest(session)})


def init_planning_session(path: Path, request, *, expected_request_sha256, max_seconds, max_rounds) -> dict:
    """Record one pinned initial request, an absolute deadline and the total round limit."""
    initial = _verify_request(request, expected_request_sha256)
    if type(max_seconds) is not int or not 1 <= max_seconds <= MAX_TIMEOUT_SECONDS:
        raise ValueError(f"Planning session seconds must be an integer from 1 to {MAX_TIMEOUT_SECONDS}")
    if type(max_rounds) is not int or max_rounds < 1:
        raise ValueError("Planning session rounds must be a positive integer including the first round")
    if initial["max_seconds"] > max_seconds:
        raise ValueError("The first request time limit exceeds the planning session time limit")
    budget = max_seconds * _NS_PER_SECOND
    session_path, lock = _session_paths(path)
    with file_lock(lock, record="Planning session"):
        if session_path.exists():
            session = _read_session(session_path)
            if (session["initial_request_sha256"] != expected_request_sha256
                    or session["max_rounds"] != max_rounds
                    or session["deadline_unix_ns"] - session["started_unix_ns"] != budget):
                raise ValueError("A planning session already exists with different inputs")
            return session
        started = time_ns()
        session = {
            "schema_version": 1,
            "initial_request_sha256": expected_request_sha256,
            "current_request_sha256": expected_request_sha256,
            "started_unix_ns": started,
            "deadline_unix_ns": started + budget,
            "last_observed_unix_ns": started,
            "max_rounds": max_rounds,
            "completed_rounds": 0,
            "last_revision": None,
        }
        _write_session(session_path, session)
        return session


def revise_planning_session(
    path: Path, request, adoption_bytes, feedback_bytes, *,
    expected_request_sha256, expected_adoption_sha256, expected_feedback_sha256,
) -> dict:
    """Advance at most one round and replay the last revision without spending it twice."""
    session_path, lock = _session_paths(path)
    with file_lock(lock, record="Planning session"):
        session = _read_session(session_path)
        previous = session["last_revision"]
        replay = previous is not None and previous["request_sha256"] == expected_request_sha256
        if replay:
            if (previous["adoption_sha256"], previous["evaluation_sha256"]) != (
                expected_adoption_sha256, expected_feedback_sha256,
            ):
                raise ValueError("A revision was already recorded for this request with different evidence pins")
            seconds = previous["remaining_seconds"]
            rounds = previous["remaining_rounds"]
        else:
            if session["current_request_sha256"] is None:
                raise ValueError("The planning session has already reached a terminal result")
            if session["current_request_sha256"] != expected_request_sha256:
                raise ValueError("Revision does not match the current planning session request")
            observed = time_ns()
            if observed < session["last_observed_unix_ns"]:
                raise ValueError("System clock moved backwards since the last planning session update")
            seconds = max(0, (session["deadline_unix_ns"] - observed) // _NS_PER_SECOND)
            rounds = session["max_rounds"] - session["completed_rounds"] - 1
        result = revise_planning_request(
            request, adoption_bytes, feedback_bytes,
            expected_request_sha256=expected_request_sha256,
            expected_adoption_sha256=expected_adoption_sha256,
            expected_feedback_sha256=expected_feedback_sha256,
            remaining_seconds=seconds, remaining_rounds=rounds,
        )
        if replay:
            if result != previous:
                raise ValueError("Recorded planning revision does not match the supplied evidence")
            return previous

        child = result["next_request"]
        session.update(
            current_request_sha256=child["request_sha256"] if child is not None else None,
            completed_rounds=session["completed_rounds"] + 1,
            last_observed_unix_ns=observed,
            last_revision=result,
        )
        _write_session(session_path, session)
        return result
