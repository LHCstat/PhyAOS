"""Prepare local commands for a fixed set of research workflow actions."""

import json
from pathlib import Path
import re

from .memory import nonempty
from .skill_evolution import valid_name


LOCAL_ACTION_INPUTS = {
    "memory-recall": frozenset({"project", "query"}),
    "skill-capture": frozenset({"name", "evidence"}),
    "tool-call": frozenset({"name", "version", "input"}),
    "runtime-show": frozenset({"run_id"}),
}


def _freeze(path: Path, content: bytes) -> str:
    with path.open("xb") as stream:
        stream.write(content)
    return str(path)


def _validate_json(value) -> None:
    if type(value) is dict:
        for key, child in value.items():
            if type(key) is not str:
                raise ValueError("Tool input requires string object keys")
            _validate_json(child)
    elif type(value) is list:
        for child in value:
            _validate_json(child)
    elif type(value) not in (str, int, float, bool, type(None)):
        raise ValueError("Tool input must be a JSON value")


def prepare_local_action(
    action: str, inputs: dict, attempt_dir: Path, state_dir: Path,
) -> tuple[Path, list[str]]:
    """Return the state root and PhyAOS subcommand for an existing attempt directory."""
    if not isinstance(action, str) or action not in LOCAL_ACTION_INPUTS:
        raise ValueError("Unknown local research action")
    expected = LOCAL_ACTION_INPUTS[action]
    if not isinstance(inputs, dict) or inputs.keys() != expected:
        raise ValueError(f"{action} requires exactly these inputs: {', '.join(sorted(expected))}")

    if action == "memory-recall":
        project = nonempty(inputs["project"], "Project")
        project.encode("utf-8")
        arguments = ["memory", "recall", "--format", "json"]
        if inputs["query"] is not None:
            query = nonempty(inputs["query"], "Memory query")
            query.encode("utf-8")
            if len(query) > 1024:
                raise ValueError("Memory query exceeds 1024 characters")
            arguments.append(f"--query={query}")
        return state_dir, [*arguments, "--", project]

    if action == "skill-capture":
        name = valid_name(inputs["name"])
        evidence = inputs["evidence"]
        if not isinstance(evidence, str) or not evidence.strip():
            raise ValueError("Failure evidence must be nonempty text")
        source = _freeze(attempt_dir / "action-input.txt", evidence.encode("utf-8"))
        return attempt_dir / "module", ["skill", "capture", name, source]

    if action == "tool-call":
        name, version, value = inputs["name"], inputs["version"], inputs["input"]
        if not isinstance(name, str) or not re.fullmatch(r"[a-z0-9]+(?:-[a-z0-9]+)*", name):
            raise ValueError("Tool name must be a lowercase hyphenated slug")
        if type(version) is not int or not 1 <= version < 2**63:
            raise ValueError("Tool version must be a positive integer below 2**63")
        try:
            _validate_json(value)
            payload = json.dumps(value, ensure_ascii=False, allow_nan=False, indent=2) + "\n"
        except RecursionError as error:
            raise ValueError("Tool input nesting exceeds the JSON limit") from error
        source = _freeze(attempt_dir / "action-input.json", payload.encode("utf-8"))
        return state_dir, ["tool", "call", name, source, "--version", str(version)]

    run_id = inputs["run_id"]
    if not isinstance(run_id, str) or not re.fullmatch(r"[0-9a-f]{32}", run_id):
        raise ValueError("Invalid run ID")
    return state_dir, ["show", run_id]
