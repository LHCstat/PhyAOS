"""Persist a bounded sequence of independently reviewed planning handoffs."""

from pathlib import Path
from time import time_ns

from .experiment_runner import load_json
from .research_plan import MAX_PLAN_BYTES
from .research_planning import _SHA256, _revision_from_evidence, _validate_revision_evidence, _verify_request
from .research_workflow import digest
from .runtime import MAX_TIMEOUT_SECONDS, write_json
from .skill_evolution import file_lock


_NS_PER_SECOND = 1_000_000_000
_MAX_SESSION_BYTES = MAX_PLAN_BYTES + 4096
_MAX_ROUNDS = 10_000
_SESSION_FIELDS = {
    "schema_version", "initial_request_sha256", "current_request_sha256",
    "started_unix_ns", "deadline_unix_ns", "last_observed_unix_ns",
    "max_rounds", "completed_rounds", "last_revision",
}
_REVISION_PINS = {"request_sha256", "adoption_sha256", "evaluation_sha256", "plan_sha256"}
_REVISION_FIELDS = _REVISION_PINS | {"schema_version", "remaining_seconds", "remaining_rounds", "status", "next_request"}
_SESSION_INTEGERS = {
    "started_unix_ns", "deadline_unix_ns", "last_observed_unix_ns", "max_rounds", "completed_rounds",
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
    try:
        session = load_json(payload.decode("utf-8"), unique_keys=True)
        if not isinstance(session, dict) or session.keys() != _SESSION_FIELDS | {"session_sha256"}:
            raise ValueError("Invalid planning session fields")
        expected = session.pop("session_sha256")
        actual = digest(session)
    except RecursionError as error:
        raise ValueError("Planning session JSON is nested too deeply") from error
    if actual != expected or type(session["schema_version"]) is not int or session["schema_version"] != 1:
        raise ValueError("Planning session checksum or version is invalid")
    if any(type(session[field]) is not int for field in _SESSION_INTEGERS):
        raise ValueError("Invalid planning session counters or clock")
    maximum, completed = session["max_rounds"], session["completed_rounds"]
    started, deadline, last = (session[field] for field in (
        "started_unix_ns", "deadline_unix_ns", "last_observed_unix_ns",
    ))
    initial, current = session["initial_request_sha256"], session["current_request_sha256"]
    if (not (1 <= maximum <= _MAX_ROUNDS and 0 <= completed <= maximum and 0 < started <= last)
            or not 0 < deadline - started <= MAX_TIMEOUT_SECONDS * _NS_PER_SECOND
            or not _is_pin(initial) or current is not None and not _is_pin(current)):
        raise ValueError("Invalid planning session limits or request pins")
    _validate_recorded_revision(session["last_revision"], initial, current, maximum, completed)
    return session


def _is_pin(value):
    return isinstance(value, str) and _SHA256.fullmatch(value) is not None


def _validate_recorded_revision(revision, initial, current, maximum, completed):
    if revision is None and completed == 0 and current == initial:
        return
    if (not isinstance(revision, dict) or revision.keys() != _REVISION_FIELDS or completed == 0
            or type(revision["schema_version"]) is not int or revision["schema_version"] != 1
            or any(not _is_pin(revision[field]) for field in _REVISION_PINS)
            or type(revision["remaining_seconds"]) is not int or revision["remaining_seconds"] < 0
            or type(revision["remaining_rounds"]) is not int or revision["remaining_rounds"] != maximum - completed):
        raise ValueError("Invalid recorded planning revision")
    child = revision["next_request"]
    if revision["status"] == "next_round":
        if (current is None or not isinstance(child, dict) or child.get("request_sha256") != current
                or not revision["remaining_seconds"] or not revision["remaining_rounds"]):
            raise ValueError("Invalid next request in the recorded planning revision")
    elif revision["status"] not in ("satisfied", "budget_exhausted") or child is not None or current is not None:
        raise ValueError("Invalid terminal planning revision")


def _write_session(path, session):
    write_json(path, {**session, "session_sha256": digest(session)}, max_bytes=_MAX_SESSION_BYTES)


def init_planning_session(path: Path, request, *, expected_request_sha256, max_seconds, max_rounds) -> dict:
    """Record one pinned initial request, an absolute deadline and the total round limit."""
    initial = _verify_request(request, expected_request_sha256)
    if type(max_seconds) is not int or not 1 <= max_seconds <= MAX_TIMEOUT_SECONDS:
        raise ValueError(f"Planning session seconds must be an integer from 1 to {MAX_TIMEOUT_SECONDS}")
    if type(max_rounds) is not int or not 1 <= max_rounds <= _MAX_ROUNDS:
        raise ValueError(f"Planning session rounds must be an integer from 1 to {_MAX_ROUNDS}, including the first round")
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
            before_validation = time_ns()
            if before_validation < session["last_observed_unix_ns"]:
                raise ValueError("System clock moved backwards since the last planning session update")
            rounds = session["max_rounds"] - session["completed_rounds"] - 1
        evidence = _validate_revision_evidence(
            request, adoption_bytes, feedback_bytes,
            expected_request_sha256=expected_request_sha256,
            expected_adoption_sha256=expected_adoption_sha256,
            expected_feedback_sha256=expected_feedback_sha256,
        )
        if not replay:
            observed = time_ns()
            if observed < before_validation:
                raise ValueError("System clock moved backwards during planning evidence validation")
            seconds = max(0, (session["deadline_unix_ns"] - observed) // _NS_PER_SECOND)
        result = _revision_from_evidence(*evidence, remaining_seconds=seconds, remaining_rounds=rounds)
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
