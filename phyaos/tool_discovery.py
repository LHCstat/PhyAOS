"""Find and invoke explicitly allowed releases from the local tool catalog."""

from collections.abc import Iterable
from copy import deepcopy
import re
from unicodedata import normalize

from .autoresearch import json_digest
from .tool_contract import TOOL_PERMISSION, validate_value
from .tool_factory import ToolFactory
from .tool_registry import ToolRegistry


TOOL_NAME = re.compile(r"[a-z0-9]+(?:-[a-z0-9]+)*")
WORD = re.compile(r"[^\W_]+")
RELEASE_FIELDS = ("name", "version", "permission", "contract_sha256", "source_sha256", "schema_sha256",
                  "image_id", "evaluation_id", "cases_sha256")


def _tool_ref(name, version):
    if (not isinstance(name, str) or not TOOL_NAME.fullmatch(name)
            or type(version) is not int or not 1 <= version < 2**63):
        raise ValueError("Allowlist and selection entries require a tool name and an exact positive version")
    return name, version


def validate_tool_allowlist(allowed) -> set[tuple[str, int]]:
    """Normalize explicitly allowed tool names and exact versions."""
    if not isinstance(allowed, Iterable) or isinstance(allowed, (str, bytes, dict)):
        raise ValueError("An explicit allowlist of tool name and version pairs is required")
    refs = set()
    for item in allowed:
        if not isinstance(item, (list, tuple)) or len(item) != 2:
            raise ValueError("Each allowlist entry must be a tool name and version pair")
        refs.add(_tool_ref(*item))
    return refs


def _tokens(text):
    return set(WORD.findall(normalize("NFKC", text).casefold()))


def _approved(release):
    return (release.get("status") == "published" and release.get("permission") == TOOL_PERMISSION
            and release["manifest"].get("permissions") == [TOOL_PERMISSION]
            and release["evaluation"].get("status") == "qualified")


def _receipt(release):
    return {field: release[field] for field in RELEASE_FIELDS}


def discover_tools(registry: ToolRegistry, task: str, value, *, allowed) -> dict:
    """Rank published, allowed versions by distinct matched keyword count."""
    refs = validate_tool_allowlist(allowed)
    if not isinstance(task, str) or not task.strip() or "\0" in task:
        raise ValueError("Tool discovery task must be nonempty text without NUL characters")
    validate_value(True, value, "Discovery input")
    input_sha256 = json_digest(value)
    tokens = _tokens(task)
    published = {(release["name"], release["version"]): release for release in registry.list_tools()
                 if (release["name"], release["version"]) in refs} if refs else {}
    matches, excluded = [], []
    for name, version in sorted(refs):
        release = published.get((name, version))
        matched, reason = _keyword_match(release, tokens, value)
        if reason is not None:
            excluded.append({"name": name, "version": version, "reason": reason})
            continue
        matches.append({**_receipt(release), "matched_keywords": matched, "score": len(matched),
                        "input_sha256": input_sha256})

    matches.sort(key=lambda match: (-match["score"], match["name"], match["version"]))
    status = "no_match"
    selected = None
    if matches:
        if len(matches) > 1 and matches[0]["score"] == matches[1]["score"]:
            status = "ambiguous"
        else:
            status = "matched"
            selected = deepcopy(matches[0])
    return {"status": status, "task_keywords": sorted(tokens), "input_sha256": input_sha256,
            "selected": selected, "matches": matches, "excluded": excluded}


def _keyword_match(release, tokens, value):
    if release is None:
        return [], "not_published"
    if not _approved(release):
        return [], "not_approved"
    manifest = release["manifest"]
    searchable = " ".join([release["name"], manifest["description"], *manifest.get("tags", [])])
    matched = sorted(tokens & _tokens(searchable))
    if not matched:
        return [], "keyword_mismatch"
    try:
        validate_value(manifest["input_schema"], value, "Discovery input")
    except ValueError:
        return [], "input_schema_mismatch"
    return matched, None


def require_current_tool_selection(registry: ToolRegistry, task: str, value, selected, *, allowed) -> dict:
    """Require the stored selection to match the single current result for this task and input."""
    current = discover_tools(registry, task, value, allowed=allowed)
    if (current["status"] != "matched" or not isinstance(selected, dict)
            or json_digest(current["selected"]) != json_digest(selected)):
        raise ValueError("The recorded selection does not match the unique current match for this task and input")
    return current["selected"]


def invoke_discovered_tool(factory: ToolFactory, selected: dict, value, *, allowed,
                           timeout=30, deadline=None, cancel=None, logs=None) -> dict:
    """Recheck the operator allowlist and pinned selection before Tool Factory execution."""
    refs = validate_tool_allowlist(allowed)
    if not isinstance(selected, dict) or not {*RELEASE_FIELDS, "input_sha256"} <= selected.keys():
        raise ValueError("Invocation requires a pinned discovery selection")
    name, version = _tool_ref(selected["name"], selected["version"])
    if (name, version) not in refs:
        raise ValueError("The pinned tool version is outside the explicit allowlist")
    validate_value(True, value, "Invocation input")
    value = deepcopy(value)
    if json_digest(value) != selected["input_sha256"]:
        raise ValueError("Invocation input does not match the discovered input")
    expected_release = {field: selected[field] for field in RELEASE_FIELDS}

    def verify_release(release):
        if not _approved(release) or _receipt(release) != expected_release:
            raise ValueError("The pinned release evidence does not match the published tool")

    return factory._call(name, value, version=version, timeout=timeout, deadline=deadline,
                         cancel=cancel, logs=logs, verify_release=verify_release)
