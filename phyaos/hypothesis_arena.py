"""Compare preregistered predictions using measurements with explicit units."""

from pathlib import Path
from uuid import uuid4

from .autoresearch import json_digest, numeric_score
from .experiment_runner import load_json
from .runtime import Runtime, Task, git, git_commit_file, write_json


def text(value, field):
    if not isinstance(value, str) or not value.strip() or value != value.strip():
        raise ValueError(f"{field} must be nonempty text without outer whitespace")
    return value


def number(value, field, *, minimum=None, inclusive=True):
    if not numeric_score(value):
        raise ValueError(f"{field} must be a finite number")
    if minimum is not None and (value < minimum or not inclusive and value == minimum):
        raise ValueError(f"{field} must be {'at least' if inclusive else 'greater than'} {minimum}")
    return float(value)


def records(entries, field):
    if not isinstance(entries, list):
        raise ValueError(f"{field} must be an array")
    seen = set()
    for entry in entries:
        if not isinstance(entry, dict):
            raise ValueError(f"Each {field} record must be an object")
        identifier = text(entry.get("id"), f"{field} id")
        if identifier in seen:
            raise ValueError(f"Duplicate {field} id {identifier!r}")
        seen.add(identifier)
        yield identifier, entry


def parse_experiments(entries):
    experiments = {}
    for identifier, entry in records(entries, "experiment"):
        experiments[identifier] = {
            "id": identifier,
            "observable": text(entry.get("observable"), f"{identifier} observable"),
            "method": text(entry.get("method"), f"{identifier} method"),
            "unit": text(entry.get("unit"), f"{identifier} unit"),
            "expected_sigma": number(entry.get("expected_sigma"), f"{identifier} expected_sigma",
                                     minimum=0, inclusive=False),
            "cost": number(entry.get("cost"), f"{identifier} cost", minimum=0, inclusive=False),
        }
    if not experiments:
        raise ValueError("Provide at least one experiment")
    return experiments


def verify_unit(value, experiments, experiment, context):
    if experiment not in experiments:
        raise ValueError(f"Unknown experiment {experiment!r} in {context}")
    expected = experiments[experiment]["unit"]
    if value != expected:
        raise ValueError(f"{context} unit must match {expected!r} for {experiment}")


def parse_falsifiers(value, experiments, identifier):
    if (not isinstance(value, list) or not value
            or any(not isinstance(item, str) or item not in experiments for item in value)
            or len(value) != len(set(value))):
        raise ValueError(f"{identifier} must have distinct falsifiers drawn from its experiments")
    return list(value)


def parse_hypotheses(entries, experiments):
    hypotheses = {}
    for identifier, entry in records(entries, "hypothesis"):
        supplied = entry.get("predictions")
        if not isinstance(supplied, dict) or not supplied:
            raise ValueError(f"{identifier} predictions must be a nonempty object")
        predictions = {}
        for experiment, item in supplied.items():
            if not isinstance(item, dict):
                raise ValueError(f"{identifier} predictions must be objects")
            verify_unit(item.get("unit"), experiments, experiment, identifier)
            predictions[experiment] = {
                "mean": number(item.get("mean"), f"{identifier} prediction mean"),
                "sigma": number(item.get("sigma"), f"{identifier} prediction sigma", minimum=0),
            }
        hypotheses[identifier] = {
            "id": identifier,
            "mechanism": text(entry.get("mechanism"), f"{identifier} mechanism"),
            "claim": text(entry.get("claim"), f"{identifier} claim"),
            "predictions": predictions,
            "falsifiers": parse_falsifiers(entry.get("falsifiers"), predictions, identifier),
        }
    return hypotheses


def parse_observations(entries, experiments):
    observations = []
    provenance = set()
    for identifier, entry in records(entries, "observation"):
        experiment = text(entry.get("experiment"), f"{identifier} experiment")
        verify_unit(entry.get("unit"), experiments, experiment, identifier)
        source = text(entry.get("source"), f"{identifier} source")
        if (experiment, source) in provenance:
            raise ValueError(f"Repeated observation source {source!r} for {experiment}")
        provenance.add((experiment, source))
        observations.append({
            "id": identifier, "experiment": experiment, "source": source,
            "value": number(entry.get("value"), f"{identifier} value"),
            "sigma": number(entry.get("sigma"), f"{identifier} sigma", minimum=0, inclusive=False),
        })
    return observations


def parse_combinations(entries, experiments):
    result = []
    for identifier, entry in records(entries, "combination"):
        parents = entry.get("parents")
        if not isinstance(parents, dict) or len(parents) < 2:
            raise ValueError(f"{identifier} requires at least two named parent weights")
        weights = {
            text(parent, f"{identifier} parent id"): number(weight, f"{identifier} parent weight",
                                                           minimum=0, inclusive=False)
            for parent, weight in parents.items()
        }
        result.append({
            "id": identifier, "parents": weights,
            "mechanism": text(entry.get("mechanism"), f"{identifier} mechanism"),
            "claim": text(entry.get("claim"), f"{identifier} claim"),
            "falsifiers": parse_falsifiers(entry.get("falsifiers"), experiments, identifier),
        })
    return result


def proposal_from_agent(question, experiments, backend, state_dir, timeout, existing_ids):
    seed = state_dir.resolve() / "arena-proposals" / uuid4().hex
    task = Task(
        "Read brief.json, then propose distinct scientific mechanisms for this question. Return exactly one "
        "JSON object with schema_version 1 and a nonempty hypotheses array. Each hypothesis has id, mechanism, "
        "claim, predictions (object keyed by experiment id, values with mean, sigma and the exact unit), and "
        "falsifiers (nonempty predicted experiment ids). Values must be finite; sigma is nonnegative modeled "
        "uncertainty. Mark proposals as testable assumptions by explaining the mechanism in claim. Use unique IDs "
        "that differ from reserved_hypothesis_ids in brief.json. Do not infer results of past experiments.",
        backend, seed, "read-only", timeout,
    )
    seed.mkdir(parents=True)
    brief = {"question": question, "experiments": list(experiments.values()),
             "reserved_hypothesis_ids": sorted(existing_ids)}
    write_json(seed / "brief.json", brief)
    git(seed, "init", "-q", "--template=")
    commit = git_commit_file(seed, "brief.json", (seed / "brief.json").read_bytes(),
                             "Freeze hypothesis generation brief", parent=None)
    result = Runtime(state_dir).run(task, base_commit=commit)
    receipt = {"backend": backend, "agent_run_id": result.run_id, "status": result.status,
               "accepted_ids": [], "brief_sha256": json_digest(brief), "error": result.error}
    if result.status != "succeeded":
        return {}, receipt
    try:
        payload = load_json(result.response or "", unique_keys=True)
        if (not isinstance(payload, dict) or type(payload.get("schema_version")) is not int
                or payload["schema_version"] != 1):
            raise ValueError("Proposal response must use schema_version 1")
        proposed = parse_hypotheses(payload.get("hypotheses"), experiments)
        if not proposed:
            raise ValueError("Proposal response contained no hypotheses")
        duplicate = proposed.keys() & existing_ids
        if duplicate:
            raise ValueError(f"Proposals reused reserved ids {sorted(duplicate)!r}")
    except ValueError as error:
        return {}, {**receipt, "status": "invalid", "error": str(error)}
    return proposed, {**receipt, "accepted_ids": sorted(proposed)}


def run_arena(data, *, state_dir=Path(".phyaos/runs"), propose_backend=None, proposal_timeout=120):
    """Build a ranked evidence report without exposing measurements to proposal generation."""
    if (not isinstance(data, dict) or type(data.get("schema_version")) is not int
            or data["schema_version"] != 1):
        raise ValueError("Arena input must be an object with schema_version 1")
    question = text(data.get("question"), "question")
    experiments = parse_experiments(data.get("experiments"))
    declared = parse_hypotheses(data.get("hypotheses", []), experiments)
    observations = parse_observations(data.get("observations", []), experiments)
    combinations = parse_combinations(data.get("combinations", []), experiments)
    combinations_ids = {item["id"] for item in combinations}
    if declared.keys() & combinations_ids:
        raise ValueError("duplicate candidate ID in combinations")
    if any(combinations_ids & item["parents"].keys() for item in combinations):
        raise ValueError("Nested combinations are not supported")

    report = {"schema_version": 1, "status": "completed", "input_sha256": json_digest(data),
              "question": question, "experiments": experiments, "observations": observations, "proposal": None}
    if propose_backend:
        ids = declared.keys() | combinations_ids
        proposed, report["proposal"] = proposal_from_agent(question, experiments, propose_backend,
                                                          state_dir, proposal_timeout, ids)
        declared.update(proposed)
    if not declared:
        if report["proposal"] is not None:
            return {**report, "status": "no_hypotheses"}
        raise ValueError("Provide hypotheses or request a proposal backend")

    from .arena_candidates import prepare_hypotheses
    from .arena_evidence import assess_evidence
    from .arena_followups import compare_predictions, recommend_experiments

    prepared = prepare_hypotheses(declared, combinations)
    hypotheses = prepared["hypotheses"]
    evidence = assess_evidence(hypotheses, observations)
    excluded = tuple(identifier for identifier, model in evidence["hypotheses"].items()
                     if model["status"] == "falsified")
    return {
        **report, **prepared, "evidence": evidence,
        "contrasts": compare_predictions(experiments, hypotheses, observations),
        "recommendations": recommend_experiments(experiments, hypotheses, observations,
                                                 excluded_ids=excluded),
    }
