"""Score normalized observations against preregistered arena predictions."""

from math import exp, fsum, hypot, isfinite, log, log1p


def _compare(observation: dict, prediction: dict, declared_falsifier: bool) -> dict:
    observation_id = observation["id"]
    observed_sigma = observation["sigma"]
    model_sigma = prediction["sigma"]
    value = observation["value"]
    mean = prediction["mean"]
    try:
        combined_sigma = hypot(model_sigma, observed_sigma)
        if not isfinite(combined_sigma) or combined_sigma <= 0:
            raise ValueError(f"Combined uncertainty out of range for observation {observation_id!r}")
        try:
            z = (value - mean) / combined_sigma
        except OverflowError:
            z = float("inf")
        if not isfinite(z):
            # Scaling first handles a raw difference that overflows despite a finite z.
            z = value / combined_sigma - mean / combined_sigma
    except OverflowError as error:
        raise ValueError(f"Evidence arithmetic out of range for observation {observation_id!r}") from error
    if not isfinite(z):
        raise ValueError(f"Normalized residual out of range for observation {observation_id!r}")

    assessment = "inconclusive"
    if abs(z) <= 1:
        assessment = "supports"
    elif abs(z) >= 3:
        assessment = "contradicts"

    result = {
        "observation_id": observation_id,
        "experiment": observation["experiment"],
        "source": observation["source"],
        "value": value,
        "observation_sigma": observed_sigma,
        "predicted_mean": mean,
        "prediction_sigma": model_sigma,
        "combined_sigma": combined_sigma,
        "z": z,
        "assessment": assessment,
        "declared_falsifier": declared_falsifier,
    }
    if components := prediction.get("components"):
        branches = []
        for component in components:
            branch = _compare(observation, component, declared_falsifier)
            branches.append({
                key: branch[key] for key in ("predicted_mean", "prediction_sigma", "observation_sigma",
                                            "combined_sigma", "z", "assessment")
            } | {"parent_id": component["parent_id"], "weight": component["weight"]})
        states = {branch["assessment"] for branch in branches}
        result.update(assessment=states.pop() if len(states) == 1 else "inconclusive",
                      assessment_basis="all_mixture_components", components=branches)
    return result


def _status(evidence: list[dict]) -> str:
    if not evidence:
        return "unmeasured"
    contradictions = [row for row in evidence if row["assessment"] == "contradicts"]
    if any(row["declared_falsifier"] for row in contradictions):
        return "falsified"
    if not contradictions and any(row["assessment"] == "supports" for row in evidence):
        return "supported"
    return "inconclusive"


def _gaussian_log_likelihood(row: dict) -> float:
    # The peak likelihood of the observation alone gives a common reference
    # for every candidate and cancels the unit-dependent Gaussian constant.
    model_sigma = row["prediction_sigma"]
    observed_sigma = row["observation_sigma"]
    if model_sigma <= observed_sigma:
        uncertainty_ratio = model_sigma / observed_sigma
        penalty = 0.5 * log1p(uncertainty_ratio * uncertainty_ratio)
    else:
        penalty = log(row["combined_sigma"]) - log(observed_sigma)
    z = row["z"]
    return (-0.5 * z) * z - penalty


def _relative_log_likelihood(row: dict) -> float:
    if not (components := row.get("components")):
        return _gaussian_log_likelihood(row)
    parts = [log(branch["weight"]) + _gaussian_log_likelihood(branch) for branch in components]
    peak = max(parts)
    return peak + log(fsum(exp(part - peak) for part in parts)) if isfinite(peak) else peak


def assess_evidence(hypotheses: dict[str, dict], observations: list[dict]) -> dict:
    """Assess normalized hypotheses and rank survivors on shared observations."""
    observations = sorted(observations, key=lambda observation: observation["id"])
    measured_experiments = {observation["experiment"] for observation in observations}
    assessed = {}
    for identifier, hypothesis in sorted(hypotheses.items()):
        predictions = hypothesis["predictions"]
        falsifiers = set(hypothesis["falsifiers"])
        evidence = []
        unpredicted = []
        for observation in observations:
            experiment = observation["experiment"]
            if experiment in predictions:
                evidence.append(_compare(observation, predictions[experiment], experiment in falsifiers))
            else:
                unpredicted.append(observation["id"])

        assessed[identifier] = {
            "status": _status(evidence),
            "evidence": evidence,
            "common_score": None,
            "missing_experiment_ids": sorted(predictions.keys() - measured_experiments),
            "unpredicted_observation_ids": unpredicted,
            "unmeasured_falsifier_ids": sorted(falsifiers - measured_experiments),
        }

    survivors = [identifier for identifier, result in assessed.items() if result["status"] != "falsified"]
    common_experiments = measured_experiments.copy() if survivors else set()
    for identifier in survivors:
        common_experiments.intersection_update(hypotheses[identifier]["predictions"])
    common_observation_ids = [observation["id"] for observation in observations
                              if observation["experiment"] in common_experiments]
    scores = {}
    for identifier, result in assessed.items():
        if not common_experiments or not common_experiments <= hypotheses[identifier]["predictions"].keys():
            continue
        terms = (_relative_log_likelihood(row) for row in result["evidence"]
                 if row["experiment"] in common_experiments)
        try:
            score = fsum(terms)
        except OverflowError as error:
            raise ValueError(f"Common evidence score out of range for hypothesis {identifier!r}") from error
        if not isfinite(score):
            raise ValueError(f"Common evidence score out of range for hypothesis {identifier!r}")
        result["common_score"] = score
        if result["status"] != "falsified":
            scores[identifier] = score

    return {
        "hypotheses": assessed,
        "common_observation_ids": common_observation_ids,
        "ranking": sorted(scores, key=lambda identifier: (-scores[identifier], identifier)),
    }
