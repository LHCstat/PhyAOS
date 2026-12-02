"""Freeze proposed paper claims grounded in exact spans of verified local text."""

from pathlib import Path
import re

from . import __version__
from .autoresearch import json_digest
from .paper_text import extract_paper_text


_ANNOTATION_FIELDS = {"schema_version", "claims", "selected_target_ids"}
_CLAIM_FIELDS = {"id", "kind", "summary", "spans"}
_SPAN_FIELDS = {"source_id", "document_path", "ordinal", "start", "end", "excerpt"}
_KINDS = ("research_problem", "result", "model", "parameter", "boundary_condition", "numerical_method")
_ID = re.compile(r"[a-z][a-z0-9_-]{0,62}")


def _fields(value, expected, label):
    if not isinstance(value, dict) or value.keys() != expected:
        raise ValueError(f"{label} requires exactly these fields: {', '.join(sorted(expected))}")


def _identifier(value, label):
    if not isinstance(value, str) or not _ID.fullmatch(value):
        raise ValueError(f"{label} must be a lowercase identifier of at most 63 characters")
    return value


def _location(span):
    return span["source_id"], span["document_path"], span["ordinal"], span["start"], span["end"]


def _page_index(extraction):
    return {
        (source["id"], document["path"], page["ordinal"]): (document, page)
        for source in extraction["sources"] for document in source["documents"] for page in document["pages"]
        if page["status"] == "extracted"
    }


def _ground_span(span, pages, extraction_version):
    _fields(span, _SPAN_FIELDS, "Claim span")
    source_id, document_path, ordinal, start, end = _location(span)
    _identifier(source_id, "Span source_id")
    if not isinstance(document_path, str) or not document_path or type(ordinal) is not int or ordinal < 1:
        raise ValueError("Claim span requires an exact document path and positive integer ordinal")
    if type(start) is not int or type(end) is not int or not 0 <= start < end:
        raise ValueError("Claim span requires nonempty integer offsets")
    location = (source_id, document_path, ordinal)
    if location not in pages:
        raise ValueError(f"Claim span does not name an extracted source page: {location!r}")
    document, page = pages[location]
    text = page["text"]
    excerpt = span["excerpt"]
    if not isinstance(excerpt, str) or not excerpt.strip() or end > len(text) or excerpt != text[start:end]:
        raise ValueError(f"Claim excerpt does not match its exact extracted source span: {location!r}")
    extractor = {"schema_version": extraction_version, "phyaos_version": __version__, "format": document["format"]}
    if "parser_version" in document:
        extractor["parser_version"] = document["parser_version"]
    return {"source_id": source_id, "document_path": document_path, "ordinal": ordinal,
            "start": start, "end": end, "excerpt": excerpt, "document_sha256": document["sha256"],
            "page_text_sha256": json_digest(text), "extractor": extractor}


def _ground_claim(claim, pages, extraction_version):
    _fields(claim, _CLAIM_FIELDS, "Paper claim")
    identifier = _identifier(claim["id"], "Claim ID")
    kind, summary = claim["kind"], claim["summary"]
    if kind not in _KINDS:
        raise ValueError(f"Unknown claim kind for {identifier}")
    if not isinstance(summary, str) or not summary.strip():
        raise ValueError(f"Claim {identifier} needs a nonblank proposed summary")
    if not isinstance(claim["spans"], list) or not claim["spans"]:
        raise ValueError(f"Claim {identifier} needs at least one exact source span")
    spans = sorted((_ground_span(span, pages, extraction_version) for span in claim["spans"]), key=_location)
    if len({_location(span) for span in spans}) != len(spans):
        raise ValueError(f"Claim {identifier} repeats a source span")
    return {"id": identifier, "kind": kind, "summary": summary, "status": "proposed", "spans": spans}


def freeze_paper_claims(snapshot: dict, root: Path, annotations: dict, *, expected_manifest_sha256: str) -> dict:
    """Bind external annotations and selected targets to text re-extracted from pinned paper evidence."""
    _fields(annotations, _ANNOTATION_FIELDS, "Paper annotations")
    if type(annotations["schema_version"]) is not int or annotations["schema_version"] != 1:
        raise ValueError("Paper annotations schema_version must be the integer 1")
    if not isinstance(annotations["claims"], list) or not annotations["claims"]:
        raise ValueError("Paper annotations need at least one claim")
    if not isinstance(annotations["selected_target_ids"], list):
        raise ValueError("Selected target IDs must be an array")
    if not isinstance(expected_manifest_sha256, str) or not expected_manifest_sha256:
        raise ValueError("An independently pinned paper manifest SHA-256 is required")
    extraction = extract_paper_text(snapshot, root, expected_sha256=expected_manifest_sha256)
    pages = _page_index(extraction)
    claims = sorted((_ground_claim(claim, pages, extraction["schema_version"]) for claim in annotations["claims"]),
                    key=lambda claim: claim["id"])
    registered = {claim["id"] for claim in claims}
    if len(registered) != len(claims):
        raise ValueError("Paper claim IDs must be unique")
    selected = sorted(_identifier(value, "Selected target ID") for value in annotations["selected_target_ids"])
    if len(set(selected)) != len(selected) or not registered.issuperset(selected):
        raise ValueError("Selected target IDs must uniquely reference existing claims")
    body = {"schema_version": 1, "manifest_sha256": extraction["manifest_sha256"],
            "claims": claims, "selected_target_ids": selected}
    return {**body, "claims_sha256": json_digest(body)}
