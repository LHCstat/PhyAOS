"""Score supplied quantitative measurements against an independently pinned paper rubric."""

from decimal import Context, Decimal
import os
from pathlib import Path
import re
import stat

from .autoresearch import json_digest, numeric_score
from .paper_intake import _check_path, _hash_file, _is_link_or_reparse


_RUBRIC_FIELDS = {"schema_version", "paper_manifest_sha256", "metrics"}
_METRIC_FIELDS = {"id", "required", "unit", "target", "absolute_tolerance"}
_ATTEMPT_FIELDS = {"schema_version", "attempt_id", "paper_manifest_sha256", "rubric_sha256", "measurements"}
_MEASUREMENT_FIELDS = {"metric_id", "status", "evidence_sha256"}
_HEX = re.compile(r"[a-fA-F0-9]{64}")
_ID = re.compile(r"[a-z][a-z0-9_-]{0,62}")
_VERDICTS = ("pass", "false", "missing", "resource_limit")


def _fields(value, expected, label):
    if not isinstance(value, dict) or value.keys() != expected:
        raise ValueError(f"{label} requires exactly these fields: {', '.join(sorted(expected))}")


def _version(value, label):
    if type(value) is not int or value != 1:
        raise ValueError(f"{label} schema_version must be the integer 1")


def _hash(value, label):
    if not isinstance(value, str) or not _HEX.fullmatch(value):
        raise ValueError(f"{label} must be a 64-digit SHA-256")
    return value.lower()


def _identifier(value, label):
    if not isinstance(value, str) or not _ID.fullmatch(value):
        raise ValueError(f"{label} must be a lowercase identifier of at most 63 characters")
    return value


def _text(value, label):
    if not isinstance(value, str) or not value or value.strip() != value or not value.isprintable():
        raise ValueError(f"{label} must be printable text without leading or trailing whitespace")
    return value


def _number(value, label):
    if not numeric_score(value):
        raise ValueError(f"{label} must be a finite JSON number")
    return value


def _metric(metric):
    _fields(metric, _METRIC_FIELDS, "Rubric metric")
    identifier = _identifier(metric["id"], "Metric id")
    required = metric["required"]
    if type(required) is not bool:
        raise ValueError(f"Metric {identifier} required must be Boolean")
    unit = _text(metric["unit"], f"Metric {identifier} unit")
    target = _number(metric["target"], f"Metric {identifier} target")
    tolerance = _number(metric["absolute_tolerance"], f"Metric {identifier} absolute_tolerance")
    if tolerance < 0:
        raise ValueError(f"Metric {identifier} absolute_tolerance must be nonnegative")
    return {"id": identifier, "required": required, "unit": unit, "target": target,
            "absolute_tolerance": tolerance}


def freeze_paper_rubric(spec: dict) -> dict:
    """Validate and hash a paper-bound set of quantitative acceptance criteria."""
    _fields(spec, _RUBRIC_FIELDS, "Paper rubric")
    _version(spec["schema_version"], "Paper rubric")
    paper = _hash(spec["paper_manifest_sha256"], "Rubric paper_manifest_sha256")
    if not isinstance(spec["metrics"], list) or not spec["metrics"]:
        raise ValueError("A paper rubric needs a nonempty array of metrics")
    metrics = sorted(map(_metric, spec["metrics"]), key=lambda metric: metric["id"])
    if len({metric["id"] for metric in metrics}) != len(metrics):
        raise ValueError("Rubric metric IDs must be unique")
    if not any(metric["required"] for metric in metrics):
        raise ValueError("A paper rubric needs at least one required metric")
    body = {"schema_version": 1, "paper_manifest_sha256": paper, "metrics": metrics}
    return {**body, "rubric_sha256": json_digest(body)}


def _verified_rubric(snapshot, pin):
    _fields(snapshot, _RUBRIC_FIELDS | {"rubric_sha256"}, "Frozen paper rubric")
    pinned = _hash(pin, "Pinned rubric SHA-256")
    provided = _hash(snapshot["rubric_sha256"], "Frozen rubric_sha256")
    if provided != pinned:
        raise ValueError("Frozen paper rubric does not match the pinned SHA-256")
    body = {key: snapshot[key] for key in _RUBRIC_FIELDS}
    observed = freeze_paper_rubric(body)
    if observed["rubric_sha256"] != provided or json_digest(body) != provided:
        raise ValueError("Frozen paper rubric SHA-256 does not match its canonical contents")
    return observed


def _measurement(row):
    if not isinstance(row, dict):
        raise ValueError("Paper measurement must be an object")
    status = row.get("status")
    if status == "measured":
        _fields(row, _MEASUREMENT_FIELDS | {"value", "unit"}, "Measured metric")
        details = {"value": _number(row["value"], "Measured value"), "unit": _text(row["unit"], "Measured unit")}
    elif status == "resource_limit":
        _fields(row, _MEASUREMENT_FIELDS | {"reason"}, "Resource-limited metric")
        details = {"reason": _text(row["reason"], "Resource limit reason")}
    else:
        raise ValueError("Measurement status must be measured or resource_limit")
    return {"metric_id": _identifier(row["metric_id"], "Measurement metric_id"),
            "status": status, "evidence_sha256": _hash(row["evidence_sha256"], "Measurement evidence_sha256"),
            **details}


def _bound_attempt(attempt, rubric):
    _fields(attempt, _ATTEMPT_FIELDS, "Paper attempt")
    _version(attempt["schema_version"], "Paper attempt")
    identifier = _identifier(attempt["attempt_id"], "Attempt id")
    for key in ("paper_manifest_sha256", "rubric_sha256"):
        if _hash(attempt[key], f"Attempt {key}") != rubric[key]:
            raise ValueError(f"Attempt {key} does not match the frozen rubric")
    if not isinstance(attempt["measurements"], list):
        raise ValueError("Attempt measurements must be an array")
    measurements = {}
    metric_ids = {metric["id"] for metric in rubric["metrics"]}
    for row in attempt["measurements"]:
        value = _measurement(row)
        metric = value["metric_id"]
        if metric not in metric_ids:
            raise ValueError(f"Attempt measurement does not name a rubric metric: {metric}")
        if metric in measurements:
            raise ValueError(f"Attempt repeats a measurement for metric {metric}")
        measurements[metric] = value
    return {"schema_version": 1, "attempt_id": identifier, "paper_manifest_sha256": rubric["paper_manifest_sha256"],
            "rubric_sha256": rubric["rubric_sha256"],
            "measurements": [measurements[key] for key in sorted(measurements)]}


def _evidence_directory(root):
    try:
        root = Path(root).absolute()
        for entry in (*reversed(root.parents), root):
            info = entry.lstat()
            if _is_link_or_reparse(info):
                raise ValueError("The measurement evidence root contains a link or reparse point")
            if not stat.S_ISDIR(info.st_mode):
                raise ValueError("The measurement evidence root must be a directory")
        resolved = root.resolve(strict=True)
        if resolved != Path(os.path.abspath(root)):
            # Windows may expand a short directory name while resolving it.
            if not info.st_ino or not os.path.samestat(info, resolved.lstat()):
                raise ValueError("The measurement evidence root must be a direct directory path")
    except (OSError, RuntimeError) as error:
        raise ValueError("Cannot access the measurement evidence root") from error
    return resolved


def _verify_local_evidence(measurements, root):
    root = _evidence_directory(root)
    verified = set()
    for row in measurements:
        digest = row["evidence_sha256"]
        if digest in verified:
            continue
        path = root / digest
        try:
            info = _check_path(path, root)
            if not stat.S_ISREG(info.st_mode):
                raise ValueError("Evidence must be a regular file")
            if _hash_file(path, info)["sha256"] != digest:
                raise ValueError("Local evidence SHA-256 does not match the measurement")
        except (OSError, ValueError, RuntimeError) as error:
            raise ValueError(f"Measurement {row['metric_id']} evidence {digest}: {error}") from error
        verified.add(digest)
    return {"mode": "local_sha256", "files": len(verified)}


def _absolute_error(value, target):
    measured, expected = Decimal(str(value)), Decimal(str(target))
    # Allow for alignment of widely separated exponents and one possible carry.
    lowest_place = min(measured.as_tuple().exponent, expected.as_tuple().exponent)
    highest_place = max(measured.adjusted(), expected.adjusted())
    arithmetic = Context(prec=highest_place - lowest_place + 2, Emin=-999, Emax=999)
    return arithmetic.subtract(measured, expected).copy_abs()


def _evaluate_metric(metric, observation):
    row = {"metric_id": metric["id"], "required": metric["required"], "target": metric["target"],
           "unit": metric["unit"], "absolute_tolerance": metric["absolute_tolerance"],
           "evidence_sha256": None, "value": None, "observed_unit": None, "absolute_error": None}
    if observation is None:
        return {**row, "status": "missing", "reason": "measurement_not_supplied"}
    row["evidence_sha256"] = observation["evidence_sha256"]
    if observation["status"] == "resource_limit":
        return {**row, "status": "resource_limit", "reason": observation["reason"]}
    row.update(value=observation["value"], observed_unit=observation["unit"])
    if observation["unit"] != metric["unit"]:
        return {**row, "status": "false", "reason": "unit_mismatch"}
    error = _absolute_error(observation["value"], metric["target"])
    passed = error <= Decimal(str(metric["absolute_tolerance"]))
    return {**row, "status": "pass" if passed else "false", "absolute_error": str(error),
            "reason": "within_tolerance" if passed else "outside_tolerance"}


def _outcome(counts):
    if counts["pass"] == sum(counts.values()):
        return "fully"
    if counts["pass"]:
        return "partially"
    if counts["false"]:
        return "failed"
    if counts["resource_limit"]:
        return "resource_limit"
    return "insufficient"


def evaluate_paper_attempt(frozen_rubric: dict, attempt: dict, *, expected_rubric_sha256: str,
                           evidence_root: Path | None = None) -> dict:
    """Evaluate committed observations and optionally verify their local evidence bytes."""
    rubric = _verified_rubric(frozen_rubric, expected_rubric_sha256)
    bound = _bound_attempt(attempt, rubric)
    evidence = _verify_local_evidence(bound["measurements"], evidence_root) if evidence_root is not None else None
    observations = {value["metric_id"]: value for value in bound["measurements"]}
    results = [_evaluate_metric(metric, observations.get(metric["id"])) for metric in rubric["metrics"]]
    counts = dict.fromkeys(_VERDICTS, 0)
    for result in results:
        if result["required"]:
            counts[result["status"]] += 1
    report = {"schema_version": 1, "attempt_id": bound["attempt_id"],
              "paper_manifest_sha256": bound["paper_manifest_sha256"], "rubric_sha256": bound["rubric_sha256"],
              "attempt_sha256": json_digest(bound), "status": _outcome(counts), "required_metrics": counts,
              "metrics": results}
    if evidence is not None:
        report["evidence_verification"] = evidence
    return report
