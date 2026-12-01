"""Compare quantitative forecasts and rank experiments that could distinguish them."""

from collections import defaultdict
from decimal import Context, Decimal, localcontext
from itertools import combinations
from math import comb
from sys import float_info


_COMPUTATION_CONTEXT = Context(prec=34)
_MAX_FLOAT = Decimal(float_info.max)


def _sigma_residual(first, second, *sigmas):
    # Extended range lets both the difference and its uncertainty exceed float range.
    difference = Decimal(first) - Decimal(second)
    variance = sum(Decimal(sigma) ** 2 for sigma in sigmas)
    if variance == 0:
        return _MAX_FLOAT.copy_sign(difference) if difference else Decimal(0)
    return difference / variance.sqrt()


def _finite_float(value):
    return float(max(-_MAX_FLOAT, min(_MAX_FLOAT, value)))


def recommend_experiments(
    experiments: dict[str, dict], hypotheses: dict[str, dict], observations: list[dict], *, excluded_ids=()
) -> list[dict]:
    """Rank unmeasured experiments by mean pair separation per unit cost.

    Separation divides a forecast gap by the quadrature sum of both model
    uncertainties and the anticipated measurement uncertainty. Pairs missing
    either forecast contribute zero to the score. Scores therefore include
    the fraction of surviving pairs covered by the experiment. Experiments
    with no forecast gap are omitted. Equal reported scores sort by experiment ID.
    """
    excluded = set(excluded_ids)
    surviving_ids = sorted(hypotheses.keys() - excluded)
    if len(surviving_ids) < 2:
        return []

    measured = {observation["experiment"] for observation in observations}
    total_pairs = comb(len(surviving_ids), 2)
    recommendations = []
    with localcontext(_COMPUTATION_CONTEXT):
        for experiment_id in sorted(experiments.keys() - measured):
            experiment = experiments[experiment_id]
            forecasts = {
                hypothesis_id: hypotheses[hypothesis_id]["predictions"][experiment_id]
                for hypothesis_id in surviving_ids
                if experiment_id in hypotheses[hypothesis_id]["predictions"]
            }
            pair_separations = []
            separation_sum = Decimal(0)
            for left_id, right_id in combinations(forecasts, 2):
                left, right = forecasts[left_id], forecasts[right_id]
                separation = abs(_sigma_residual(
                    left["mean"], right["mean"], left["sigma"], right["sigma"], experiment["expected_sigma"]
                ))
                separation_sum += separation
                pair_separations.append({
                    "hypotheses": [left_id, right_id],
                    "separation_sigma": _finite_float(separation),
                })
            if not separation_sum:
                continue

            covered_pairs = len(pair_separations)
            score = _finite_float(separation_sum / (total_pairs * Decimal(experiment["cost"])))
            recommendations.append({
                "experiment": experiment_id,
                "observable": experiment["observable"],
                "unit": experiment["unit"],
                "method": experiment["method"],
                "expected_sigma": experiment["expected_sigma"],
                "cost": experiment["cost"],
                "score": score,
                "expected_separation_sigma": _finite_float(separation_sum / covered_pairs),
                "pair_coverage": covered_pairs / total_pairs,
                "covered_pairs": covered_pairs,
                "total_pairs": total_pairs,
                "pair_separations": pair_separations,
            })
    return sorted(recommendations, key=lambda row: (-row["score"], row["experiment"]))


def compare_predictions(experiments: dict[str, dict], hypotheses: dict[str, dict], observations: list[dict]) -> list[dict]:
    """Compare common forecasts with a one pooled-sigma distinction threshold.

    Reported observations retain their sources. Their signed residuals are
    measured minus predicted values in pooled observation-and-model sigma.
    Distinct exact forecasts and values beyond float range are reported at
    the largest finite magnitude.
    """
    observed_by_experiment = defaultdict(list)
    for observation in sorted(observations, key=lambda row: row["id"]):
        observed_by_experiment[observation["experiment"]].append(observation)

    pairs = []
    with localcontext(_COMPUTATION_CONTEXT):
        for left_id, right_id in combinations(sorted(hypotheses), 2):
            left = hypotheses[left_id]["predictions"]
            right = hypotheses[right_id]["predictions"]
            comparisons = []
            states = set()
            for experiment_id in sorted(left.keys() & right.keys()):
                experiment = experiments[experiment_id]
                first, second = left[experiment_id], right[experiment_id]
                predictions = {left_id: first, right_id: second}
                separation = abs(_sigma_residual(
                    first["mean"], second["mean"], first["sigma"], second["sigma"]
                ))
                state = "distinct" if separation >= 1 else "coincident"
                states.add(state)
                measured = [
                    {
                        "id": observation["id"],
                        "value": observation["value"],
                        "sigma": observation["sigma"],
                        "source": observation["source"],
                        "prediction_residuals_sigma": {
                            hypothesis_id: _finite_float(_sigma_residual(
                                observation["value"], forecast["mean"],
                                observation["sigma"], forecast["sigma"]
                            ))
                            for hypothesis_id, forecast in predictions.items()
                        },
                    }
                    for observation in observed_by_experiment.get(experiment_id, ())
                ]
                comparisons.append({
                    "experiment": experiment_id,
                    "observable": experiment["observable"],
                    "unit": experiment["unit"],
                    "state": state,
                    "measurement_state": "measured" if measured else "unmeasured",
                    "predictions": {left_id: dict(first), right_id: dict(second)},
                    "separation_sigma": _finite_float(separation),
                    "observations": measured,
                })
            pair_state = "mixed" if len(states) > 1 else next(iter(states), "no_common_predictions")
            pairs.append({"hypotheses": [left_id, right_id], "state": pair_state, "comparisons": comparisons})
    return pairs
