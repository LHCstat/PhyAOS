"""Freeze declared paper references and the local evidence available for a study."""

from hashlib import file_digest
import os
from pathlib import Path
import re
import stat
import string
from urllib.parse import unquote, urlsplit

from .autoresearch import json_digest


_SOURCE_FIELDS = {"id", "role", "doi", "arxiv", "url", "path", "sha256"}
_ROLES = {"manuscript", "supplement", "code", "data"}
_HEX = re.compile(r"[a-fA-F0-9]{64}")
_DOI = re.compile(r"10\.[0-9]{4,}(?:\.[0-9]+)*/[^\s\x00-\x1f\x7f]+", re.IGNORECASE | re.ASCII)
_ARXIV = re.compile(r"(?:[0-9]{2}(?:0[1-9]|1[0-2])\.[0-9]{4,5}|"
                    r"[a-z][a-z0-9.-]*/[0-9]{2}(?:0[1-9]|1[0-2])[0-9]{3})(?:v[1-9][0-9]*)?",
                    re.IGNORECASE | re.ASCII)
_ASCII_LOWER = str.maketrans(string.ascii_uppercase, string.ascii_lowercase)


def _text(value, field):
    if not isinstance(value, str) or not value or value.strip() != value:
        raise ValueError(f"{field} must be nonempty text without leading or trailing whitespace")
    if not all(character.isprintable() for character in value):
        raise ValueError(f"{field} contains a nonprintable character")
    return value


def _https(value):
    value = _text(value, "Source URL")
    if any(character.isspace() for character in value) or "\\" in value:
        raise ValueError("Source URL must be an absolute HTTPS URL without credentials")
    try:
        parts = urlsplit(value)
        if parts.scheme == "https" and parts.hostname and not parts.username and not parts.password:
            # Access the parsed port to reject invalid numeric and out-of-range ports.
            port = parts.port
            if "@" not in parts.netloc and port != 0:
                return parts
    except ValueError:
        pass
    raise ValueError("Source URL must be an absolute HTTPS URL without credentials")


def _doi(value):
    value = _text(value, "DOI")
    if "://" in value:
        parts = _https(value)
        if parts.hostname not in {"doi.org", "dx.doi.org"} or parts.query or parts.fragment:
            raise ValueError("Use a DOI name or an HTTPS DOI resolver URL")
        value = _text(unquote(parts.path[1:], errors="strict"), "DOI")
    if not _DOI.fullmatch(value):
        raise ValueError("Invalid DOI name")
    return value.translate(_ASCII_LOWER)


def _arxiv(value):
    value = _text(value, "arXiv ID")
    if "://" in value:
        parts = _https(value)
        if parts.hostname not in {"arxiv.org", "www.arxiv.org"} or parts.query or parts.fragment:
            raise ValueError("Use an arXiv ID or an HTTPS arXiv abstract or PDF URL")
        if parts.path.startswith("/abs/"):
            value = parts.path.removeprefix("/abs/")
        elif parts.path.startswith("/pdf/"):
            value = parts.path.removeprefix("/pdf/").removesuffix(".pdf")
        else:
            raise ValueError("Use an arXiv abstract or PDF URL")
    elif value[:6].lower() == "arxiv:":
        value = value[6:]
    if not _ARXIV.fullmatch(value):
        raise ValueError("Invalid arXiv ID")
    return value.lower()


def _relative_path(value):
    value = _text(value, "Evidence path")
    parts = value.split("/")
    if any(part in {"", ".", ".."} for part in parts) or any(char in value for char in '\\:<>"|?*'):
        raise ValueError("Evidence path must use relative slash-separated names inside the intake root")
    return parts


def _source_definition(source):
    if not isinstance(source, dict) or not {"id", "role"} <= source.keys() <= _SOURCE_FIELDS:
        raise ValueError("Each source needs an id, a role, and supported provenance fields")
    source_id = _text(source["id"], "Source ID")
    if not re.fullmatch(r"[a-z][a-z0-9_-]{0,62}", source_id):
        raise ValueError("Source ID must be a lowercase slug of at most 63 characters")
    role = _text(source["role"], "Source role")
    if role not in _ROLES:
        raise ValueError(f"Unsupported source role for {source_id}")
    result = {"id": source_id, "role": role}
    if "doi" in source:
        result["doi"] = _doi(source["doi"])
    if "arxiv" in source:
        result["arxiv"] = _arxiv(source["arxiv"])
    if "url" in source:
        _https(source["url"])
        result["url"] = source["url"]
    if "path" in source:
        _relative_path(source["path"])
        result["path"] = source["path"]
    if not {"doi", "arxiv", "url", "path"}.intersection(result):
        raise ValueError(f"Source {source_id} needs a DOI, arXiv ID, URL, or local path")
    if "sha256" in source:
        expected = _text(source["sha256"], "Expected SHA-256")
        if "path" not in result or not _HEX.fullmatch(expected):
            raise ValueError(f"Expected SHA-256 for {source_id} needs a local path and 64 hexadecimal digits")
        result["sha256"] = expected.lower()
    return result


def _is_link_or_reparse(info):
    return (stat.S_ISLNK(info.st_mode)
            or bool(getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT))


def _check_path(path, root):
    relative = path.relative_to(root).as_posix()
    parts = _relative_path(relative)
    try:
        entry = root
        for part in parts:
            entry /= part
            info = entry.lstat()
            if _is_link_or_reparse(info):
                raise ValueError(f"Evidence path contains a link or reparse point: {relative}")
        resolved = path.resolve(strict=True)
        if resolved != path or not resolved.is_relative_to(root):
            raise ValueError(f"Evidence path is redirected or outside the intake root: {relative}")
        return info
    except OSError as error:
        raise ValueError(f"Cannot access local evidence: {relative}") from error


def _stamp(info):
    return info.st_dev, info.st_ino, info.st_mode, info.st_size, info.st_mtime_ns


def _open_for_hashing(path, flags):
    return os.open(path, flags | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0))


def _hash_file(path, info):
    with open(path, "rb", opener=_open_for_hashing) as stream:
        actual = os.fstat(stream.fileno())
        if _stamp(actual) != _stamp(info):
            raise ValueError("Local file changed before hashing")
        digest = file_digest(stream, "sha256").hexdigest()
        if _stamp(os.fstat(stream.fileno())) != _stamp(info):
            raise ValueError("Local file changed while hashing")
    return {"kind": "file", "size_bytes": info.st_size, "sha256": digest}


def _file_evidence(source, root):
    if "path" not in source:
        return {"kind": "reference_only"}
    start = root.joinpath(*_relative_path(source["path"]))
    info = _check_path(start, root)
    if stat.S_ISREG(info.st_mode):
        result = _hash_file(start, info)
    elif stat.S_ISDIR(info.st_mode):
        entries = []
        pending = list(start.iterdir())
        while pending:
            path = pending.pop()
            relative = path.relative_to(start).as_posix()
            entry_info = _check_path(path, root)
            if stat.S_ISDIR(entry_info.st_mode):
                entries.append({"path": relative, "kind": "directory"})
                pending.extend(path.iterdir())
            elif stat.S_ISREG(entry_info.st_mode):
                entries.append({"path": relative, **_hash_file(path, entry_info)})
            else:
                raise ValueError(f"Local evidence must be a regular file or directory: {relative}")
        entries.sort(key=lambda entry: entry["path"])
        result = {"kind": "directory", "entries": entries, "sha256": json_digest(entries)}
    else:
        raise ValueError("Local evidence must be a regular file or directory")
    if source.get("sha256", result["sha256"]) != result["sha256"]:
        raise ValueError("Local evidence did not match the expected SHA-256")
    return result


def freeze_paper_manifest(manifest: dict, root: Path) -> dict:
    """Return a deterministic snapshot of the manifest and explicitly supplied local evidence."""
    if not isinstance(manifest, dict) or manifest.keys() != {"schema_version", "sources"}:
        raise ValueError("Paper intake manifest requires schema_version and sources")
    if type(manifest["schema_version"]) is not int or manifest["schema_version"] != 1:
        raise ValueError("Paper intake schema_version must be the integer 1")
    if not isinstance(manifest["sources"], list) or not manifest["sources"]:
        raise ValueError("Paper intake needs a nonempty array of sources")
    sources = sorted(map(_source_definition, manifest["sources"]), key=lambda source: source["id"])
    if len({source["id"] for source in sources}) != len(sources):
        raise ValueError("Duplicate source ID in paper intake manifest")
    if all(source["role"] != "manuscript" for source in sources):
        raise ValueError("Paper intake needs at least one manuscript source")
    try:
        root = Path(root).resolve(strict=True)
    except OSError as error:
        raise ValueError("Cannot access the paper intake root") from error
    if not root.is_dir():
        raise ValueError("Paper intake root must be a directory")
    snapshots = []
    for source in sources:
        try:
            evidence = _file_evidence(source, root)
        except (ValueError, OSError) as error:
            raise ValueError(f"Source {source['id']}: {error}") from error
        snapshots.append({**source, "evidence": evidence})
    result = {"schema_version": 1, "sources": snapshots}
    return {**result, "manifest_sha256": json_digest(result)}


def verify_paper_manifest(snapshot: dict, root: Path, *, expected_sha256: str | None = None) -> dict:
    """Verify the snapshot digest and recompute evidence from the supplied root."""
    if not isinstance(snapshot, dict) or snapshot.keys() != {"schema_version", "sources", "manifest_sha256"}:
        raise ValueError("Invalid frozen paper manifest")
    if not isinstance(snapshot["sources"], list) or any(not isinstance(item, dict) for item in snapshot["sources"]):
        raise ValueError("Invalid sources in frozen paper manifest")
    body = {"schema_version": snapshot["schema_version"], "sources": snapshot["sources"]}
    if json_digest(body) != snapshot["manifest_sha256"]:
        raise ValueError("Frozen paper manifest SHA-256 does not match its contents")
    if expected_sha256 is not None:
        expected_sha256 = _text(expected_sha256, "Pinned paper manifest SHA-256")
        if not _HEX.fullmatch(expected_sha256) or expected_sha256.lower() != snapshot["manifest_sha256"]:
            raise ValueError("Frozen paper manifest does not match the pinned SHA-256")
    manifest = {"schema_version": body["schema_version"], "sources": [
        {key: value for key, value in source.items() if key != "evidence"} for source in body["sources"]
    ]}
    observed = freeze_paper_manifest(manifest, root)
    for expected, actual in zip(snapshot["sources"], observed["sources"], strict=True):
        if expected != actual:
            raise ValueError(f"Frozen evidence differs for source {expected['id']}")
    return observed
