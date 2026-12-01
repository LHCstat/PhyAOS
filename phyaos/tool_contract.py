"""Validation for JSON-stdio tool manifests and independent evaluation cases."""

from __future__ import annotations

from copy import deepcopy
from math import isfinite
import re
from typing import Any

from jsonschema import Draft202012Validator
from jsonschema.exceptions import SchemaError, ValidationError
from referencing import Registry
from referencing.exceptions import NoSuchResource, Unresolvable
from referencing.jsonschema import DRAFT202012


TOOL_PERMISSION = "json-stdio"
_DIALECT = "https://json-schema.org/draft/2020-12/schema"
_TOOL_NAME = re.compile(r"[a-z0-9]+(?:-[a-z0-9]+)*")
_MANIFEST_FIELDS = {"schema_version", "name", "description", "input_schema", "output_schema", "permissions"}


def _object_fields(value: object, label: str, required: set[str], optional: tuple[str, ...] = ()) -> dict:
    if type(value) is not dict or any(type(key) is not str for key in value):
        raise ValueError(f"{label} must be a JSON object")
    missing = required - value.keys()
    extra = value.keys() - required - set(optional)
    if missing:
        raise ValueError(f"{label} is missing fields: {', '.join(sorted(missing))}")
    if extra:
        raise ValueError(f"{label} has unexpected fields: {', '.join(sorted(extra))}")
    return value


def _check_version(document: dict, label: str) -> None:
    version = document["schema_version"]
    if type(version) is not int or version != 1:
        raise ValueError(f"{label}.schema_version must be 1")


def _text(value: object, label: str) -> str:
    if type(value) is not str or not value.strip():
        raise ValueError(f"{label} must be nonempty text")
    return value.strip()


def _json_key(value: Any) -> Any:
    """Produce a hashable key using JSON types and numerical equality."""
    kind = type(value)
    if value is None or kind in (bool, str):
        return kind, value
    if kind is int or (kind is float and isfinite(value)):
        return int, value
    if kind is list:
        return list, tuple(_json_key(item) for item in value)
    if kind is dict and all(type(key) is str for key in value):
        return dict, frozenset((key, _json_key(item)) for key, item in value.items())
    raise ValueError("expected finite JSON with string object keys")


def _checked_json_key(value: Any, label: str) -> Any:
    try:
        return _json_key(value)
    except (ValueError, RecursionError) as error:
        raise ValueError(f"{label} must contain only finite JSON values with string object keys") from error


def json_equal(left: Any, right: Any) -> bool:
    """Compare JSON values structurally, distinguishing booleans from numbers."""
    try:
        return _json_key(left) == _json_key(right)
    except (ValueError, RecursionError):
        return False


def _deny_retrieval(uri: str):
    raise NoSuchResource(ref=uri)


def _schema_validator(schema: Any, label: str) -> Draft202012Validator:
    _checked_json_key(schema, label)
    try:
        Draft202012Validator.check_schema(schema)
    except SchemaError as error:
        raise ValueError(f"{label} has an invalid Draft 2020-12 schema at {error.json_path}: {error.message}") from error

    root = DRAFT202012.create_resource(schema)
    registry = Registry(retrieve=_deny_retrieval).with_resource(root.id() or "", root).crawl()
    pending = [(root, registry.resolver_with_root(root))]
    locations = set()
    references = []
    while pending:
        resource, resolver = pending.pop()
        node = resource.contents
        locations.add(id(node))
        if type(node) is bool:
            continue
        if node.get("$schema", _DIALECT).rstrip("#") != _DIALECT:
            raise ValueError(f"{label} must use JSON Schema Draft 2020-12")
        references.extend((node[key], resolver) for key in ("$ref", "$dynamicRef") if key in node)
        pending.extend((child, resolver.in_subresource(child)) for child in resource.subresources())

    # Check every reference, including ones in branches that no case has exercised.
    for reference, resolver in references:
        message = f"{label} reference {reference!r} does not resolve to a local schema"
        try:
            target = resolver.lookup(reference).contents
        except (Unresolvable, ValueError, TypeError) as error:
            raise ValueError(message) from error
        if id(target) not in locations:
            raise ValueError(message)
    return Draft202012Validator(schema, registry=registry)


def _validate(validator: Draft202012Validator, value: Any, label: str) -> Any:
    key = _checked_json_key(value, label)
    try:
        validator.validate(value)
    except ValidationError as error:
        raise ValueError(f"{label} at {error.json_path}: {error.message}") from error
    except (Unresolvable, RecursionError) as error:
        raise ValueError(f"{label} could not be evaluated against its schema: {error}") from error
    return key


def validate_value(schema: Any, value: Any, label: str) -> None:
    """Raise ValueError unless value is finite JSON conforming to schema."""
    _validate(_schema_validator(schema, label), value, label)


def parse_manifest(document: object) -> dict[str, Any]:
    """Validate a versioned tool contract and return a normalized copy."""
    manifest = _object_fields(document, "manifest", _MANIFEST_FIELDS, ("tags",))
    _check_version(manifest, "manifest")
    name = manifest["name"]
    if type(name) is not str or not _TOOL_NAME.fullmatch(name):
        raise ValueError("manifest.name must be a lowercase hyphenated slug")
    description = _text(manifest["description"], "manifest.description")
    if manifest["permissions"] != [TOOL_PERMISSION]:
        raise ValueError(f"manifest.permissions must contain only {TOOL_PERMISSION!r}")
    for field in ("input_schema", "output_schema"):
        _schema_validator(manifest[field], f"manifest.{field}")

    result = deepcopy(manifest)
    result["description"] = description
    if "tags" in manifest:
        tags = manifest["tags"]
        if type(tags) is not list:
            raise ValueError("manifest.tags must be a list of text")
        result["tags"] = [_text(tag, "manifest.tags entry") for tag in tags]
    return result


def parse_cases(document: object, manifest: dict[str, Any]) -> dict[str, Any]:
    """Validate training and holdout examples using the parsed tool manifest."""
    cases = _object_fields(document, "cases", {"schema_version", "train", "holdout"})
    _check_version(cases, "cases")
    input_validator = _schema_validator(manifest["input_schema"], "manifest.input_schema")
    output_validator = _schema_validator(manifest["output_schema"], "manifest.output_schema")
    result: dict[str, Any] = {"schema_version": 1, "train": [], "holdout": []}
    ids = set()
    training_inputs = {}
    for split in ("train", "holdout"):
        entries = cases[split]
        if type(entries) is not list or not entries:
            raise ValueError(f"cases.{split} must be a nonempty list")
        for index, entry in enumerate(entries):
            label = f"cases.{split}[{index}]"
            case = _object_fields(entry, label, {"id", "input", "expected"})
            case_id = _text(case["id"], f"{label}.id")
            if case_id in ids:
                raise ValueError(f"{label} has duplicate case ID {case_id!r}")
            ids.add(case_id)
            label = f"cases.{split}[{case_id!r}]"
            key = _validate(input_validator, case["input"], f"{label}.input")
            if split == "train":
                training_inputs.setdefault(key, case_id)
            elif key in training_inputs:
                raise ValueError(f"{label}.input duplicates train case {training_inputs[key]!r}")
            _validate(output_validator, case["expected"], f"{label}.expected")
            result[split].append({"id": case_id, "input": deepcopy(case["input"]), "expected": deepcopy(case["expected"])})
    return result
