"""Extract local manuscript and supplement text from verified paper source bytes."""

from hashlib import sha256
import os
from pathlib import Path, PurePosixPath
import stat
from tempfile import SpooledTemporaryFile

from .paper_intake import _check_path, _relative_path, _stamp, verify_paper_manifest


_FORMATS = {".pdf": "pdf", ".txt": "text", ".md": "markdown", ".markdown": "markdown"}
_TEXT_ROLES = {"manuscript", "supplement"}


def _copy_verified_file(relative, evidence, root, destination):
    path = root.joinpath(*_relative_path(relative))
    info = _check_path(path, root)
    if not stat.S_ISREG(info.st_mode) or info.st_size != evidence["size_bytes"]:
        raise ValueError(f"Frozen file size or type changed before extraction: {relative}")
    digest = sha256()
    size = 0
    with path.open("rb") as source:
        if _stamp(os.fstat(source.fileno())) != _stamp(info):
            raise ValueError(f"Frozen file changed before extraction: {relative}")
        for block in iter(lambda: source.read(1024 * 1024), b""):
            size += len(block)
            if size > evidence["size_bytes"]:
                raise ValueError(f"Frozen file size changed during extraction: {relative}")
            digest.update(block)
            destination.write(block)
        if _stamp(os.fstat(source.fileno())) != _stamp(info):
            raise ValueError(f"Frozen file changed during extraction: {relative}")
    if size != evidence["size_bytes"] or digest.hexdigest() != evidence["sha256"]:
        raise ValueError(f"Frozen file SHA-256 mismatch during extraction: {relative}")
    destination.seek(0)


def _text_page(ordinal, text):
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    return {"ordinal": ordinal, "status": "extracted" if text.strip() else "blank", "text": text}


def _aggregate_status(items):
    statuses = {item["status"] for item in items}
    if not statuses:
        return "blank"
    if len(statuses) == 1:
        return next(iter(statuses))
    if statuses <= {"extracted", "blank"}:
        return "extracted"
    return "partial" if statuses & {"extracted", "partial"} else "unavailable"


def _pdf_entry(dictionary, key):
    value = dictionary.get(key)
    if value is None:
        return None
    resolved = value.get_object()
    if resolved is None:
        raise ValueError(f"Unresolved PDF reference for {key}")
    return resolved


def _pdf_page_count(reader):
    from pypdf.generic import ArrayObject, DictionaryObject, NullObject, StreamObject

    catalog = _pdf_entry(reader.trailer, "/Root")
    if (not isinstance(catalog, DictionaryObject) or isinstance(catalog, StreamObject)
            or _pdf_entry(catalog, "/Type") != "/Catalog"):
        raise ValueError("Invalid PDF catalog")
    root = _pdf_entry(catalog, "/Pages")
    if (not isinstance(root, DictionaryObject) or isinstance(root, StreamObject)
            or _pdf_entry(root, "/Type") != "/Pages"):
        raise ValueError("Invalid PDF page tree root")

    # Let pypdf flatten the tree with its traversal limits before checking for entries it skips.
    count = len(reader.pages)
    seen = set()
    pending = [(root, None)]
    while pending:
        node, expected_parent = pending.pop()
        if not isinstance(node, DictionaryObject) or isinstance(node, StreamObject) or id(node) in seen:
            raise ValueError("Invalid or repeated PDF page tree entry")
        seen.add(id(node))
        parent = _pdf_entry(node, "/Parent")
        if parent is not None and not isinstance(parent, NullObject) and parent is not expected_parent:
            raise ValueError("Invalid PDF page tree parent")
        kind = _pdf_entry(node, "/Type")
        if kind == "/Pages":
            kids = _pdf_entry(node, "/Kids")
            if not isinstance(kids, ArrayObject):
                raise ValueError("PDF page tree children must be an array")
            pending.extend((child.get_object(), node) for child in kids)
        elif kind != "/Page":
            raise ValueError("Non-page entry in PDF page tree")
    return count


def _pdf_page_text(page):
    from pypdf.generic import ArrayObject, DictionaryObject, NullObject, StreamObject

    resources = _pdf_entry(page, "/Resources")
    if resources is not None and not isinstance(resources, NullObject) and (
        not isinstance(resources, DictionaryObject) or isinstance(resources, StreamObject)
    ):
        raise ValueError("PDF page resources must be a dictionary")
    contents = _pdf_entry(page, "/Contents")
    if contents is None or isinstance(contents, NullObject):
        return ""
    streams = contents if isinstance(contents, ArrayObject) else (contents,)
    if not all(isinstance(stream.get_object(), StreamObject) for stream in streams):
        raise ValueError("PDF page contents must be a stream or a stream array")
    return page.extract_text() or ""


def _extract_pdf(stream):
    try:
        from pypdf import PdfReader, __version__
        from pypdf.errors import PyPdfError
    except ModuleNotFoundError as error:
        if error.name != "pypdf":
            raise
        return {"status": "dependency_unavailable", "pages": []}

    failures = (PyPdfError, ValueError, KeyError, TypeError, NotImplementedError)
    try:
        reader = PdfReader(stream)
        if reader.is_encrypted:
            return {"status": "encrypted", "pages": [], "parser_version": __version__}
        count = _pdf_page_count(reader)
    except failures:
        return {"status": "invalid", "pages": [], "parser_version": __version__}
    pages = []
    for ordinal in range(1, count + 1):
        try:
            page = _text_page(ordinal, _pdf_page_text(reader.pages[ordinal - 1]))
        except failures:
            page = {"ordinal": ordinal, "status": "invalid", "text": ""}
        pages.append(page)
    return {"status": _aggregate_status(pages), "pages": pages, "parser_version": __version__}


def _extract_document(relative, evidence, root):
    file_format = _FORMATS.get(PurePosixPath(relative).suffix.lower(), "unsupported")
    document = {"path": relative, "sha256": evidence["sha256"], "size_bytes": evidence["size_bytes"],
                "format": file_format}
    if file_format == "unsupported":
        return {**document, "status": "unsupported", "pages": []}
    with SpooledTemporaryFile(max_size=8 * 1024 * 1024) as spool:
        _copy_verified_file(relative, evidence, root, spool)
        if file_format == "pdf":
            return {**document, **_extract_pdf(spool)}
        try:
            page = _text_page(1, spool.read().decode("utf-8-sig"))
        except UnicodeDecodeError:
            return {**document, "status": "invalid", "pages": []}
    return {**document, "status": page["status"], "pages": [page]}


def _extract_source(source, root):
    evidence = source["evidence"]
    report = {"id": source["id"], "role": source["role"]}
    if evidence["kind"] == "reference_only":
        return {**report, "status": "reference_only", "documents": []}
    if evidence["kind"] == "file":
        documents = [_extract_document(source["path"], evidence, root)]
    else:
        documents = [
            _extract_document(f"{source['path']}/{entry['path']}", entry, root)
            for entry in evidence["entries"] if entry["kind"] == "file"
        ]
    return {**report, "status": _aggregate_status(documents), "documents": documents}


def extract_paper_text(snapshot: dict, root: Path, *, expected_sha256: str | None = None) -> dict:
    """Verify a frozen paper intake snapshot and extract only local manuscript and supplement text."""
    root = Path(root).resolve(strict=True)
    verified = verify_paper_manifest(snapshot, root, expected_sha256=expected_sha256)
    return {"schema_version": 1, "manifest_sha256": verified["manifest_sha256"], "sources": [
        _extract_source(source, root) for source in verified["sources"] if source["role"] in _TEXT_ROLES
    ]}
