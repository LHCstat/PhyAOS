"""Freeze an explicit plan or a supported offline research goal."""

from graphlib import CycleError, TopologicalSorter
import re

from .experiment_runner import load_json


_FENCE = re.compile(r" {0,3}(`{3,}|~{3,})(.*)")
_FHS_GOAL = re.compile(
    r"(?:#{1,6}[ \t]+)?(?:"
    r"(?:please[ \t]+)?reproduce(?:[ \t]+and[ \t]+verify)?[ \t]+(?:the[ \t]+)?FHS[ \t-]+2005"
    r"(?:[ \t]+(?:paper|study))?(?:[ \t]+and[ \t]+verify(?:[ \t]+the[ \t]+archive)?)?"
    r"|请?[ \t]*(?:复现|复算)(?:并[ \t]*(?:验证|验算|校验))?[ \t]*FHS[ \t-]+2005"
    r"(?:[ \t]*论文)?(?:[ \t]*并[ \t]*(?:验证|验算|校验)(?:[ \t]*归档)?)?"
    r")[ \t]*[.!。！]?",
    re.IGNORECASE | re.ASCII,
)
_IDENTIFIER = re.compile(r"[a-z][a-z0-9_-]{0,62}")
MAX_PLAN_BYTES = 1 << 20
_MAX_DEPTH = 32
_MAX_STEPS = 128
_MAX_PARALLELISM = 16
_MAX_ATTEMPTS = 10
_MAX_SECONDS = 86400
_PLAN_FIELDS = {"schema_version", "project", "steps"}
_PLAN_OPTIONS = {"max_seconds", "parallelism"}
_STEP_FIELDS = {"id", "action"}
_STEP_OPTIONS = {"inputs", "after", "attempts", "timeout", "approval", "when"}


def _utf8(value: str) -> bytes:
    try:
        return value.encode("utf-8")
    except UnicodeEncodeError as error:
        raise ValueError("Research plans must contain valid Unicode") from error


def _split_document(markdown: str) -> tuple[str, str | None]:
    if not isinstance(markdown, str):
        raise ValueError("Research task must be Markdown text")
    if len(markdown) > MAX_PLAN_BYTES or len(_utf8(markdown)) > MAX_PLAN_BYTES:
        raise ValueError(f"Research task exceeds the {MAX_PLAN_BYTES}-byte size limit")
    normalized = markdown.replace("\r\n", "\n").replace("\r", "\n")
    lines = normalized.split("\n")
    fence = None
    span = None
    for position, line in enumerate(lines):
        match = _FENCE.fullmatch(line)
        if not match:
            continue
        marker, info = match[1], match[2].strip()
        if fence is None:
            if marker[0] != "`" or "`" not in info:
                fence = (marker, position, marker == "```" and info == "phyaos-plan")
            continue
        opening, start, is_plan = fence
        if marker[0] != opening[0] or len(marker) < len(opening) or info:
            continue
        if is_plan:
            if span is not None:
                raise ValueError("Provide exactly one fenced phyaos-plan JSON block")
            span = (start, position)
        fence = None
    if fence is not None and fence[2]:
        raise ValueError("Unclosed phyaos-plan fence")
    if span is None:
        return normalized.strip(), None
    start, end = span
    surrounding = ("\n".join(lines[:start]).strip(), "\n".join(lines[end + 1:]).strip())
    return "\n\n".join(part for part in surrounding if part), "\n".join(lines[start + 1:end])


def _normalize_json(value, depth=0):
    if depth > _MAX_DEPTH:
        raise ValueError(f"Research plan JSON exceeds the {_MAX_DEPTH}-level nesting limit")
    if isinstance(value, dict):
        ordered = {}
        for key, item in sorted(value.items()):
            _utf8(key)
            ordered[key] = _normalize_json(item, depth + 1)
        return ordered
    if isinstance(value, list):
        return [_normalize_json(item, depth + 1) for item in value]
    if isinstance(value, str):
        _utf8(value)
    return value


def _members(value, required, allowed, label):
    if not isinstance(value, dict):
        raise ValueError(f"{label} must be a JSON object")
    missing = required - value.keys()
    unknown = value.keys() - allowed
    if missing:
        raise ValueError(f"{label} is missing required fields: {', '.join(sorted(missing))}")
    if unknown:
        raise ValueError(f"{label} has unknown fields: {', '.join(sorted(unknown))}")


def _identifier(value, label):
    if not isinstance(value, str) or not _IDENTIFIER.fullmatch(value):
        raise ValueError(f"{label} must match {_IDENTIFIER.pattern}")
    return value


def _count(value, limit, label):
    if type(value) is not int or not 1 <= value <= limit:
        raise ValueError(f"{label} must be an integer between 1 and {limit}")
    return value


def _seconds(value, label):
    if type(value) not in (int, float) or not 0 < value <= _MAX_SECONDS:
        raise ValueError(f"{label} must be a finite number greater than 0 and at most {_MAX_SECONDS}")
    return int(value) if isinstance(value, float) and value.is_integer() else value


def _reference(value, dependencies, step_key, label):
    source = _identifier(value[step_key], f"{label}.{step_key}")
    if source not in dependencies:
        raise ValueError(f"{label} must reference a direct dependency listed in after: {source!r}")
    _identifier(value["field"], f"{label}.field")


def _input_references(value, dependencies, label):
    if isinstance(value, dict):
        if "$step" in value:
            fields = {"$step", "field"}
            _members(value, fields, fields, label)
            _reference(value, dependencies, "$step", label)
        else:
            for key, item in value.items():
                _input_references(item, dependencies, f"{label}.{key}")
    elif isinstance(value, list):
        for position, item in enumerate(value):
            _input_references(item, dependencies, f"{label}[{position}]")


def _step(value):
    _members(value, _STEP_FIELDS, _STEP_FIELDS | _STEP_OPTIONS, "step")
    identifier = _identifier(value["id"], "step id")
    label = f"step {identifier!r}"
    dependencies = value.get("after", [])
    if not isinstance(dependencies, list):
        raise ValueError(f"{label} after must be an array of step IDs")
    after = sorted(_identifier(dependency, f"{label} after") for dependency in dependencies)
    if len(set(after)) != len(after):
        raise ValueError(f"{label} after contains a duplicate dependency")
    inputs = value.get("inputs", {})
    if not isinstance(inputs, dict) or "$step" in inputs:
        raise ValueError(f"{label} inputs must be a JSON object with references inside its values")
    _input_references(inputs, after, f"{label} inputs")
    approval = value.get("approval", False)
    if type(approval) is not bool:
        raise ValueError(f"{label} approval must be a Boolean")
    result = {
        "action": _identifier(value["action"], f"{label} action"),
        "after": after,
        "approval": approval,
        "attempts": _count(value.get("attempts", 1), _MAX_ATTEMPTS, f"{label} attempts"),
        "id": identifier,
        "inputs": inputs,
        "timeout": _seconds(value.get("timeout", 60), f"{label} timeout"),
    }
    if "when" in value:
        condition = value["when"]
        fields = {"step", "field", "equals"}
        _members(condition, fields, fields, f"{label} when")
        _reference(condition, after, "step", f"{label} when")
        result["when"] = condition
    return result


def _steps(value):
    if not isinstance(value, list) or not 1 <= len(value) <= _MAX_STEPS:
        raise ValueError(f"steps must be a JSON array of between 1 and {_MAX_STEPS} steps")
    steps = sorted((_step(step) for step in value), key=lambda step: step["id"])
    graph = {step["id"]: step["after"] for step in steps}
    if len(graph) != len(steps):
        raise ValueError("steps contain a duplicate ID")
    for identifier, dependencies in graph.items():
        missing = set(dependencies) - graph.keys()
        if missing:
            raise ValueError(f"step {identifier!r} has an unknown dependency: {min(missing)!r}")
    try:
        TopologicalSorter(graph).prepare()
    except CycleError as error:
        raise ValueError("steps contain a dependency cycle") from error
    return steps


def load_plan_json(payload: str, *, wrapped: bool = False):
    """Decode precise JSON, allowing one enclosing level for saved adoptions."""
    try:
        data = load_json(payload, unique_keys=True, preserve_decimal=True)
    except RecursionError as error:
        raise ValueError(f"Research plan JSON exceeds the {_MAX_DEPTH}-level nesting limit") from error
    except ValueError as error:
        raise ValueError(f"Invalid phyaos-plan JSON: {error}") from error
    return _normalize_json(data, -int(wrapped))


def validate_plan_controls(project, max_seconds, parallelism) -> dict:
    """Normalize the controls shared by planning requests and execution plans."""
    return {
        "max_seconds": _seconds(max_seconds, "max_seconds"),
        "parallelism": _count(parallelism, _MAX_PARALLELISM, "parallelism"),
        "project": _identifier(project, "project"),
    }


def _validated_plan(description: str, data: dict) -> dict:
    _members(data, _PLAN_FIELDS, _PLAN_FIELDS | _PLAN_OPTIONS, "research plan")
    if type(data["schema_version"]) is not int or data["schema_version"] != 1:
        raise ValueError("Research plan schema_version must be the integer 1")
    return {
        "description": description,
        **validate_plan_controls(data["project"], data.get("max_seconds", 300), data.get("parallelism", 1)),
        "schema_version": 1,
        "steps": _steps(data["steps"]),
    }


def validate_execution_plan(plan: dict) -> dict:
    """Apply the same contract when an already decoded plan enters the scheduler."""
    if not isinstance(plan, dict) or not isinstance(plan.get("description"), str):
        raise ValueError("Execution plan must be an object with a text description")
    description = plan["description"]
    _utf8(description)
    data = {key: value for key, value in plan.items() if key != "description"}
    return _validated_plan(description, _normalize_json(data))


def parse_plan(markdown: str) -> dict:
    """Read one phyaos-plan fence and return a validated, normalized research plan."""
    description, payload = _split_document(markdown)
    if payload is None:
        raise ValueError("Provide exactly one fenced phyaos-plan JSON block")
    return _validated_plan(description, load_plan_json(payload))


def parse_task(markdown: str) -> dict:
    """Prefer the explicit plan, or freeze a recognized one-line FHS 2005 goal."""
    description, payload = _split_document(markdown)
    if payload is not None:
        return _validated_plan(description, load_plan_json(payload))
    first_line = next((line.expandtabs(4) for line in markdown.splitlines() if line.strip()), "")
    if first_line.startswith("    ") or not _FHS_GOAL.fullmatch(description):
        raise ValueError("Unsupported natural-language goal. Provide one fenced phyaos-plan JSON block.")
    return _validated_plan(description, {
        "schema_version": 1,
        "project": "fhs-reproduction",
        "steps": [
            {"id": "fhs", "action": "reproduce", "timeout": 120, "inputs": {"study": "fhs-2005"}},
            {
                "id": "verify", "action": "verify-reproduction", "timeout": 120, "after": ["fhs"],
                "inputs": {"directory": {"$step": "fhs", "field": "directory"}},
            },
        ],
    })
