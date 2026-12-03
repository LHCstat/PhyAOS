"""Freeze and compare paired PhyBench experiment records offline."""

from collections import Counter
from hashlib import sha256
import json
import math
import re
from statistics import fmean, stdev

from .experiment_runner import load_json


CATEGORIES = (
    "mathematical-derivation", "quantum-mechanics", "condensed-matter", "numerical-computation",
    "scientific-programming", "computational-materials", "research-debugging", "data-analysis",
    "physical-law-discovery", "paper-reproduction", "scientific-hypothesis-design", "long-horizon-research",
)
QUALITY = ("correctness", "reliability", "reproducibility", "recovery", "continuity")
RESOURCES = ("elapsed_seconds", "tokens", "cost_usd", "human_interventions")
METRICS = (*QUALITY, *RESOURCES)
STATUSES = ("completed", "failed", "timed_out", "interrupted", "blocked")
DIGEST = re.compile(r"[a-f0-9]{64}")
SLUG = re.compile(r"[a-z0-9]+(?:-[a-z0-9]+)*")
BUDGET_METRICS = {"elapsed_seconds": "seconds", "tokens": "tokens", "cost_usd": "cost_usd"}
MAX_OBSERVATION_BYTES = 1 << 20
_RUN_FIELDS = ("schema_version", "arm", "task", "category", "seed", "features", "controls", "input", "run_sha256")
_RESULT_IDENTITY = ("arm", "task", "seed")
_RESULT_BINDINGS = ("manifest_sha256", "controls_sha256", "input_sha256", "rubric_sha256")


def _members(value, required, field, optional=()):
    if not isinstance(value, dict) or not set(required) <= value.keys() <= set(required) | set(optional):
        raise ValueError(f"Invalid fields for {field}")
    return value


def _text(value, field, *, limit=200):
    if not isinstance(value, str) or not value or value != value.strip() or len(value) > limit:
        raise ValueError(f"Invalid {field}")
    try:
        value.encode("utf-8")
    except UnicodeEncodeError as error:
        raise ValueError(f"Invalid {field}: expected valid Unicode") from error
    return value


def _slug(value, field):
    if not isinstance(value, str) or len(value) > 80 or not SLUG.fullmatch(value):
        raise ValueError(f"Invalid {field}")
    return value


def _number(value, field, *, maximum=10**12, integer=False):
    allowed_types = (int,) if integer else (int, float)
    if type(value) not in allowed_types or not 0 <= value <= maximum:
        raise ValueError(f"Invalid {field}")
    return value


def _set_list(value, item_parser, field, *, minimum=0):
    if not isinstance(value, list) or len(value) < minimum:
        raise ValueError(f"Invalid {field} list")
    items = [item_parser(item, field) for item in value]
    if len(set(items)) != len(items):
        raise ValueError(f"Duplicate {field}")
    return sorted(items)


def _json_value(value, depth=0):
    if depth > 32:
        raise ValueError("Input or rubric exceeds JSON nesting limit")
    if isinstance(value, dict) and all(type(key) is str for key in value):
        return {key: _json_value(child, depth + 1) for key, child in value.items()}
    if isinstance(value, list):
        return [_json_value(child, depth + 1) for child in value]
    if type(value) in (str, bool, int, type(None)) or type(value) is float and math.isfinite(value):
        return value
    raise ValueError("Input and rubric require finite JSON values with string object keys")


def _digest(value):
    canonical = json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=True, allow_nan=False)
    return sha256(canonical.encode("ascii")).hexdigest()


def _controls(value):
    _members(value, ("model", "model_version", "permissions", "budget"), "controls")
    budget = _members(value["budget"], ("seconds", "tokens", "cost_usd"), "budget")
    seconds = _number(budget["seconds"], "budget.seconds")
    if seconds == 0:
        raise ValueError("budget.seconds must be positive")
    return {
        "model": _text(value["model"], "model"),
        "model_version": _text(value["model_version"], "model_version"),
        "permissions": _set_list(value["permissions"], _slug, "permission"),
        "budget": {
            "seconds": seconds,
            "tokens": _number(budget["tokens"], "budget.tokens", integer=True),
            "cost_usd": _number(budget["cost_usd"], "budget.cost_usd"),
        },
    }


def _arm(value):
    _members(value, ("id", "features"), "arm")
    return {"id": _slug(value["id"], "arm ID"), "features": _set_list(value["features"], _slug, "feature")}


def _seed(value, field):
    return _number(value, field, maximum=2**53 - 1, integer=True)


def _task(value):
    _members(value, ("id", "category", "seeds", "input", "rubric"), "task")
    if value["category"] not in CATEGORIES:
        raise ValueError("Unknown task category")
    if not isinstance(value["rubric"], dict) or not value["rubric"]:
        raise ValueError("Task rubric must be a nonempty object")
    return {
        "id": _slug(value["id"], "task ID"), "category": value["category"],
        "seeds": _set_list(value["seeds"], _seed, "seed", minimum=1),
        "input": _json_value(value["input"]), "rubric": _json_value(value["rubric"]),
    }


def _sorted_rows(value, parser, field, *, minimum):
    if not isinstance(value, list) or len(value) < minimum:
        raise ValueError(f"Invalid {field} list")
    rows = sorted((parser(item) for item in value), key=lambda row: row["id"])
    if len({row["id"] for row in rows}) != len(rows):
        raise ValueError(f"Duplicate {field} ID")
    return rows


def freeze_manifest(manifest: dict) -> dict:
    """Return a normalized manifest and digest bindings for external runners."""
    _members(manifest, ("schema_version", "evidence_kind", "baseline", "controls", "arms", "tasks"), "manifest")
    if type(manifest["schema_version"]) is not int or manifest["schema_version"] != 1:
        raise ValueError("Unsupported manifest schema version")
    if manifest["evidence_kind"] not in ("fixture", "observed"):
        raise ValueError("Manifest evidence_kind must be fixture or observed")
    arms = _sorted_rows(manifest["arms"], _arm, "arm", minimum=2)
    tasks = _sorted_rows(manifest["tasks"], _task, "task", minimum=1)
    baseline = _slug(manifest["baseline"], "baseline arm ID")
    if baseline not in {arm["id"] for arm in arms}:
        raise ValueError("Baseline arm is absent from the manifest")
    controls = _controls(manifest["controls"])
    normalized = {
        "schema_version": 1, "evidence_kind": manifest["evidence_kind"], "baseline": baseline,
        "controls": controls, "arms": arms, "tasks": tasks,
    }
    return {
        "manifest": normalized, "manifest_sha256": _digest(normalized), "controls_sha256": _digest(controls),
        "task_digests": {task["id"]: {"input_sha256": _digest(task["input"]), "rubric_sha256": _digest(task["rubric"])}
                         for task in tasks},
    }


def _verified_manifest(frozen):
    if not isinstance(frozen, dict) or "manifest" not in frozen:
        raise ValueError("Frozen manifest does not match its digest bindings")
    observed = freeze_manifest(frozen["manifest"])
    if observed != frozen:
        raise ValueError("Frozen manifest does not match its digest bindings")
    return observed


def _pinned_manifest(frozen, pin):
    if not isinstance(pin, str) or not DIGEST.fullmatch(pin):
        raise ValueError("Expected manifest pin must be a SHA-256 digest")
    observed = _verified_manifest(frozen)
    if observed["manifest_sha256"] != pin:
        raise ValueError("Frozen manifest does not match the expected pin")
    return observed


def _run_digest(frozen, fields):
    return _digest({"kind": "phybench-run-v1", "manifest_sha256": frozen["manifest_sha256"], "run": fields})


def _run_envelope(frozen, arm, task, seed):
    fields = {
        "schema_version": 1, "arm": arm["id"], "task": task["id"], "category": task["category"], "seed": seed,
        "features": list(arm["features"]), "controls": _controls(frozen["manifest"]["controls"]),
        "input": _json_value(task["input"]),
    }
    return {**fields, "run_sha256": _run_digest(frozen, fields)}


def plan_runs(frozen: dict, *, expected_manifest_sha256: str) -> list[dict]:
    """Build one portable request for each frozen arm, task, and seed."""
    verified = _pinned_manifest(frozen, expected_manifest_sha256)
    manifest = verified["manifest"]
    return [_run_envelope(verified, arm, task, seed) for arm in manifest["arms"]
            for task in manifest["tasks"] for seed in task["seeds"]]


def evaluation_request(frozen: dict, run: dict, *, expected_manifest_sha256: str) -> dict:
    """Recover the frozen rubric and result bindings for an exact run request."""
    verified = _pinned_manifest(frozen, expected_manifest_sha256)
    _members(run, _RUN_FIELDS, "run request")
    arm_id = _slug(run["arm"], "run arm")
    task_id = _slug(run["task"], "run task")
    seed = _seed(run["seed"], "run seed")
    manifest = verified["manifest"]
    arm = next((item for item in manifest["arms"] if item["id"] == arm_id), None)
    task = next((item for item in manifest["tasks"] if item["id"] == task_id), None)
    if arm is None or task is None or seed not in task["seeds"]:
        raise ValueError(f"Unplanned run {(arm_id, task_id, seed)!r}")
    expected = _run_envelope(verified, arm, task, seed)["run_sha256"]
    fields = {key: _json_value(value) for key, value in run.items() if key != "run_sha256"}
    if type(run["run_sha256"]) is not str or run["run_sha256"] != expected or _run_digest(verified, fields) != expected:
        raise ValueError("Run request does not match its frozen binding")
    return {
        "schema_version": 1, "arm": arm_id, "task": task_id, "seed": seed, "run_sha256": expected,
        "manifest_sha256": verified["manifest_sha256"], "controls_sha256": verified["controls_sha256"],
        **verified["task_digests"][task_id], "rubric": _json_value(task["rubric"]),
    }


def _metrics(value, status):
    required = ("correctness", "reliability", "reproducibility") if status == "completed" else ()
    _members(value, required, "result metrics", METRICS)
    metrics = dict.fromkeys(METRICS)
    for name, datum in value.items():
        if datum is not None or name in required:
            metrics[name] = _number(datum, name, maximum=1 if name in QUALITY else 10**12,
                                    integer=name in ("tokens", "human_interventions"))
    return metrics


def _result(row, frozen, expected):
    _members(row, (*_RESULT_IDENTITY, *_RESULT_BINDINGS, "status", "metrics", "evidence_sha256"),
             "result", ("failure_reason",))
    key = (_slug(row["arm"], "result arm"), _slug(row["task"], "result task"), _seed(row["seed"], "result seed"))
    if key not in expected:
        raise ValueError(f"Unplanned result {key!r}")
    bindings = {field: frozen[field] for field in ("manifest_sha256", "controls_sha256")}
    bindings.update(frozen["task_digests"][key[1]])
    for field, bound in bindings.items():
        if row[field] != bound:
            raise ValueError(f"Result {key!r} has mismatched {field}")
    evidence = row["evidence_sha256"]
    if not isinstance(evidence, str) or not DIGEST.fullmatch(evidence):
        raise ValueError("Result evidence_sha256 must be a SHA-256 digest")
    status = row["status"]
    if status not in STATUSES:
        raise ValueError("Unknown result status")
    reason = row.get("failure_reason")
    if status != "completed":
        reason = _text(reason, "failure reason", limit=1000)
    elif reason is not None:
        raise ValueError("A completed result cannot include a failure reason")

    metrics = _metrics(row["metrics"], status)
    budget = frozen["manifest"]["controls"]["budget"]
    unmeasured = [metric for metric in BUDGET_METRICS if metrics[metric] is None]
    violations = [metric for metric, limit in BUDGET_METRICS.items()
                  if metrics[metric] is not None and metrics[metric] > budget[limit]]
    return key, {"status": status, "failure_reason": reason, "evidence_sha256": evidence,
                 "budget_violations": violations, "budget_unmeasured": unmeasured, "metrics": metrics}


def record_result(frozen: dict, run: dict, observation_bytes: bytes, *, expected_manifest_sha256: str) -> dict:
    """Validate a scorer's observation and bind its original bytes to a comparison row."""
    bindings = evaluation_request(frozen, run, expected_manifest_sha256=expected_manifest_sha256)
    if type(observation_bytes) is not bytes or not 1 <= len(observation_bytes) <= MAX_OBSERVATION_BYTES:
        raise ValueError(f"Scoring observation must be between 1 and {MAX_OBSERVATION_BYTES} bytes")
    try:
        observation = load_json(observation_bytes.decode("utf-8-sig"), unique_keys=True, preserve_decimal=True)
    except RecursionError as error:
        raise ValueError("Scoring observation JSON is nested too deeply") from error
    except ValueError as error:
        raise ValueError(f"Invalid scoring observation JSON: {error}") from error
    _members(observation, ("run_sha256", "status", "metrics"), "scoring observation", ("failure_reason",))
    if observation["run_sha256"] != bindings["run_sha256"]:
        raise ValueError("Scoring observation belongs to a different run")
    if observation["status"] == "completed" and "failure_reason" in observation:
        raise ValueError("A completed observation cannot include a failure reason")
    row = {field: bindings[field] for field in (*_RESULT_IDENTITY, *_RESULT_BINDINGS)}
    row.update(status=observation["status"], metrics=observation["metrics"],
               evidence_sha256=sha256(observation_bytes).hexdigest())
    if "failure_reason" in observation:
        row["failure_reason"] = observation["failure_reason"]
    identity = tuple(bindings[field] for field in _RESULT_IDENTITY)
    _result(row, frozen, {identity})
    return row


def _budget_verified(row):
    return row["status"] != "missing" and not row["budget_unmeasured"]


def _qualified(row):
    return row["status"] == "completed" and _budget_verified(row) and not row["budget_violations"]


def _summary(values):
    return {
        "count": len(values), "mean": fmean(values) if values else None,
        "min": min(values) if values else None, "max": max(values) if values else None,
        "sample_stddev": stdev(values) if len(values) > 1 else None,
    }


def _arm_report(rows):
    observed = [row for row in rows if row["status"] != "missing"]
    completed = [row for row in observed if row["status"] == "completed"]
    verified = sum(_budget_verified(row) for row in observed)
    qualified = sum(_qualified(row) for row in observed)
    unverified = [row for row in completed if not _budget_verified(row)]
    measured = [row["metrics"]["cost_usd"] for row in observed if row["metrics"]["cost_usd"] is not None]
    return {
        "planned_repeats": len(rows), "observed_repeats": len(observed),
        "outcomes": dict(Counter(row["status"] for row in rows)),
        "raw_completion_rate": len(completed) / len(rows),
        "raw_observed_completion_rate": len(completed) / len(observed) if observed else None,
        "budget_verified_repeats": verified, "qualified_completions": qualified,
        "budget_verified_completion_rate": qualified / verified if verified else None,
        "over_budget_repeats": sum(bool(row["budget_violations"]) for row in observed),
        "budget_unverified_repeats": len(observed) - verified,
        "budget_unverified_completions": len(unverified),
        "budget_unverified_quality": {
            name: _summary([row["metrics"][name] for row in unverified if row["metrics"][name] is not None])
            for name in QUALITY
        },
        "cost": {"measured_repeats": len(measured), "unknown_repeats": len(observed) - len(measured),
                 "known_total_usd": math.fsum(measured) if measured else None},
        "metrics": {
            name: _summary([row["metrics"][name] for row in observed
                            if row["metrics"][name] is not None and (name not in QUALITY or _qualified(row))])
            for name in METRICS
        },
    }


def _pair(task, seed, baseline, candidate):
    deltas = {}
    raw_delta = None
    if baseline["status"] != "missing" and candidate["status"] != "missing":
        raw_delta = int(candidate["status"] == "completed") - int(baseline["status"] == "completed")
        if _budget_verified(baseline) and _budget_verified(candidate):
            deltas["qualified_completion"] = int(_qualified(candidate)) - int(_qualified(baseline))
        for name in (*QUALITY, *RESOURCES):
            if name in QUALITY and not (_qualified(baseline) and _qualified(candidate)):
                continue
            before, after = baseline["metrics"][name], candidate["metrics"][name]
            if before is not None and after is not None:
                deltas[name] = after - before
    return {
        "task": task["id"], "seed": seed, "category": task["category"], "baseline": baseline, "candidate": candidate,
        "deltas": deltas, "raw_completion_delta": raw_delta,
        "regressions": [name for name, delta in deltas.items()
                        if (name in RESOURCES and delta > 0) or (name not in RESOURCES and delta < 0)],
    }


def compare_results(frozen: dict, results: list[dict]) -> dict:
    """Compare supplied outputs for every planned task/seed, including missing pairs."""
    frozen = _verified_manifest(frozen)
    if not isinstance(results, list):
        raise ValueError("Results must be a list")

    manifest = frozen["manifest"]
    baseline_id = manifest["baseline"]
    arms = {arm["id"]: arm["features"] for arm in manifest["arms"]}
    task_repeats = [(task, seed) for task in manifest["tasks"] for seed in task["seeds"]]
    expected = {(arm, task["id"], seed) for arm in arms for task, seed in task_repeats}
    observed = {}
    for raw in results:
        key, row = _result(raw, frozen, expected)
        if key in observed:
            raise ValueError(f"Duplicate result for {key!r}")
        observed[key] = row

    missing = {"status": "missing"}
    arm_rows = {
        arm: [observed.get((arm, task["id"], seed), missing) for task, seed in task_repeats]
        for arm in arms
    }
    comparisons = {}
    for arm, features in arms.items():
        if arm == baseline_id:
            continue
        pairs = [_pair(task, seed, baseline, candidate) for (task, seed), baseline, candidate in
                 zip(task_repeats, arm_rows[baseline_id], arm_rows[arm], strict=True)]
        comparisons[arm] = {
            "features_added": sorted(set(features) - set(arms[baseline_id])),
            "features_removed": sorted(set(arms[baseline_id]) - set(features)),
            "paired_deltas": {name: _summary([pair["deltas"][name] for pair in pairs if name in pair["deltas"]])
                              for name in ("qualified_completion", *METRICS)},
            "raw_paired_completion_delta": _summary([pair["raw_completion_delta"] for pair in pairs
                                                     if pair["raw_completion_delta"] is not None]),
            "pairs_with_raw_completion_regressions": sum(pair["raw_completion_delta"] == -1 for pair in pairs),
            "pairs_with_regressions": sum(bool(pair["regressions"]) for pair in pairs),
            "pairs": pairs,
        }
    return {
        "schema_version": 1, "evidence_kind": manifest["evidence_kind"], "baseline": baseline_id,
        "manifest_sha256": frozen["manifest_sha256"], "controls_sha256": frozen["controls_sha256"],
        "controls": _controls(manifest["controls"]),
        "arms": {arm: _arm_report(rows) for arm, rows in arm_rows.items()}, "comparisons": comparisons,
    }
