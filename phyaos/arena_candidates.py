"""Prepare distinct arena hypotheses and explicitly declared mixtures."""

from difflib import SequenceMatcher
import math
import re
import unicodedata


_WORD = re.compile(r"[^\W_]+")
_CJK_RUN = re.compile(r"([\u3040-\u30ff\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff\U00020000-\U000323af]+)")
_MATH_MARKER = re.compile(r"[+−±-]?(?:\d+(?:\.\d+)?|\.\d+)(?:e[+-]?\d+)?|(?<!\w)-(?!\w)|[+<=>±−×÷≤≥≠/]")
_CJK_POLARITY = re.compile(
    r"升高|降低|上升|下降|上调|下调|上調|下調|增强|增強|减弱|減弱|强化|強化|弱化|"
    r"促进|促進|抑制|更强|更強|更弱|更高|更低|更大|更小|[不无無未非负負正增减減]"
)
_POLARITY_WORDS = {
    "not", "no", "never", "none", "neither", "nor", "without", "cannot", "absent", "present",
    "positive", "negative", "increase", "increases", "decrease", "decreases", "higher", "lower", "above", "below",
    "stronger", "weaker", "strengthen", "strengthens", "weaken", "weakens", "enhance", "enhances",
    "suppress", "suppresses", "larger", "smaller", "greater", "lesser", "more", "less", "gain", "loss",
    "stabilize", "stabilizes", "destabilize", "destabilizes", "promote", "promotes", "inhibit", "inhibits",
    "attractive", "repulsive", "ferromagnetic", "antiferromagnetic",
}
_ARTICLES = {"a", "an", "the"}
_CLAIM_SIMILARITY = 0.88
_PREDICTION_TOLERANCE = 1e-9
_WEIGHT_SUM_TOLERANCE = 1e-12


def prepare_hypotheses(hypotheses: dict[str, dict], combinations: list[dict]) -> dict:
    """Resolve base aliases and synthesize mixtures from frozen base predictions.

    A base alias points to the first matching representative by candidate ID.
    Each match compares against the representative directly. Claim matching uses
    lexical resemblance after Unicode normalization and preserves polarity and
    numerical markers. Predictions must cover the same experiments, with mean
    separation at most 1e-9 of the smaller sigma and sigmas within 1e-9 relative.

    Mixture parents may name base aliases. Nested mixtures are invalid. Lineage
    records declared weights, resolved weights after roundoff correction, and
    the intersection of the parents' experiment IDs. All rows are sorted by ID.
    """
    canonical, aliases, duplicates = _deduplicate(hypotheses)
    combination_ids = {row["id"] for row in combinations}
    if len(combination_ids) != len(combinations) or combination_ids & hypotheses.keys():
        raise ValueError("duplicate candidate ID in combinations")

    lineage = []
    for definition in sorted(combinations, key=lambda row: row["id"]):
        candidate, ancestry = _synthesize(definition, canonical, aliases, combination_ids)
        canonical[candidate["id"]] = candidate
        lineage.append(ancestry)
    return {"hypotheses": dict(sorted(canonical.items())), "duplicates": duplicates, "lineage": lineage}


def _normalized_text(value):
    return unicodedata.normalize("NFKC", value).casefold().replace("’", "'").strip()


def _math_markers(value):
    return tuple(marker.replace("−", "-") for marker in _MATH_MARKER.findall(value))


def _claim_profile(value):
    normalized = _normalized_text(value)
    expanded = normalized.replace("n't", " not")
    markers = (
        _math_markers(expanded),
        tuple(word for word in _WORD.findall(expanded) if word in _POLARITY_WORDS),
        tuple(_CJK_POLARITY.findall(expanded)),
    )
    tokens = []
    for index, part in enumerate(_CJK_RUN.split(expanded)):
        if index % 2:
            tokens.extend(part[position:position + 2] for position in range(max(1, len(part) - 1)))
        else:
            tokens.extend(word for word in _WORD.findall(part) if word not in _ARTICLES)
    return normalized, tokens, markers


def _claim_similarity(left, right):
    if left[0] == right[0]:
        return 1.0
    if not left[1] or not right[1] or left[2] != right[2]:
        return 0.0
    return min(
        SequenceMatcher(None, left[1], right[1], autojunk=False).ratio(),
        SequenceMatcher(None, right[1], left[1], autojunk=False).ratio(),
    )


def _same_predictions(left, right):
    for experiment_id, first in left.items():
        second = right[experiment_id]
        mean_tolerance = _PREDICTION_TOLERANCE * min(first["sigma"], second["sigma"])
        if not math.isclose(first["mean"], second["mean"], rel_tol=0, abs_tol=mean_tolerance):
            return False
        if not math.isclose(first["sigma"], second["sigma"], rel_tol=_PREDICTION_TOLERANCE):
            return False
    return True


def _deduplicate(hypotheses):
    groups = {}
    canonical = {}
    aliases = {}
    duplicates = []
    for candidate_id, candidate in sorted(hypotheses.items()):
        mechanism = _normalized_text(candidate["mechanism"])
        predictions = candidate["predictions"]
        key = (tuple(_WORD.findall(mechanism)) or (mechanism,), _math_markers(mechanism),
               frozenset(candidate["falsifiers"]), frozenset(predictions))
        group = groups.setdefault(key, [])
        claim = _claim_profile(candidate["claim"])
        for representative_id, representative_claim in group:
            if not _same_predictions(predictions, canonical[representative_id]["predictions"]):
                continue
            similarity = _claim_similarity(claim, representative_claim)
            if similarity >= _CLAIM_SIMILARITY:
                aliases[candidate_id] = representative_id
                duplicates.append({"id": candidate_id, "representative_id": representative_id, "similarity": similarity})
                break
        else:
            canonical[candidate_id] = candidate
            group.append((candidate_id, claim))
    return canonical, aliases, duplicates


def _synthesize(definition, canonical, aliases, combination_ids):
    candidate_id = definition["id"]
    parents = dict(sorted(definition["parents"].items()))
    if len(parents) < 2:
        raise ValueError(f"combination {candidate_id!r} requires at least two parents")
    if any(type(weight) not in (int, float) or not 0 < weight <= 1 for weight in parents.values()):
        raise ValueError(f"combination {candidate_id!r} requires positive finite parent weights no greater than 1")
    total = math.fsum(parents.values())
    if not math.isclose(total, 1.0, rel_tol=0, abs_tol=_WEIGHT_SUM_TOLERANCE):
        raise ValueError(f"combination {candidate_id!r} parent weights must sum to 1")

    resolved = {}
    for parent_id, weight in parents.items():
        if parent_id in combination_ids:
            raise ValueError(f"combination {candidate_id!r} cannot use nested combinations ({parent_id!r})")
        representative = aliases.get(parent_id, parent_id)
        if representative not in canonical:
            raise ValueError(f"combination {candidate_id!r} names unknown parent {parent_id!r}")
        if representative in resolved:
            raise ValueError(f"combination {candidate_id!r} names the same canonical parent {representative!r} twice")
        resolved[representative] = weight / total
    resolved = dict(sorted(resolved.items()))

    parent_predictions = [canonical[parent_id]["predictions"] for parent_id in resolved]
    common = set.intersection(*(set(predictions) for predictions in parent_predictions))
    if not common:
        raise ValueError(f"combination {candidate_id!r} has no common predictions among parents")
    invalid_falsifiers = set(definition["falsifiers"]) - common
    if invalid_falsifiers:
        raise ValueError(f"combination {candidate_id!r} has falsifiers outside common predictions: "
                         f"{', '.join(sorted(invalid_falsifiers))}")

    predictions = {}
    for experiment_id in sorted(common):
        rows = [parent[experiment_id] for parent in parent_predictions]
        try:
            predictions[experiment_id] = _mixture_moments(rows, resolved.values())
        except OverflowError as exc:
            raise ValueError(f"combination {candidate_id!r} prediction for {experiment_id!r} exceeds finite range") from exc
        predictions[experiment_id]["components"] = [
            {"parent_id": parent_id, "weight": weight, **row}
            for (parent_id, weight), row in zip(resolved.items(), rows, strict=True)
        ]
    lineage = {
        "id": candidate_id, "parents": parents, "canonical_parents": resolved,
        "prediction_ids": list(predictions), "method": "convex_mixture_moment_match",
    }
    candidate = {field: definition[field] for field in ("id", "mechanism", "claim", "falsifiers")}
    return {**candidate, "predictions": predictions}, lineage


def _mixture_moments(rows, weights):
    means = [row["mean"] for row in rows]
    sigmas = [row["sigma"] for row in rows]
    weights = tuple(weights)
    mean = math.fsum(weight * value for weight, value in zip(weights, means, strict=True))
    reference = means[weights.index(max(weights))]
    offsets = [mean - reference for mean in means]
    # Center near the parents so rounding on a large common offset cannot add variance.
    if any(not math.isfinite(offset) for offset in offsets):
        reference, offsets = 0.0, means
    center = math.fsum(weight * offset for weight, offset in zip(weights, offsets))

    terms = []
    for weight, offset, sigma in zip(weights, offsets, sigmas):
        root_weight = math.sqrt(weight)
        deviation = offset - center
        weighted_deviation = (root_weight * deviation if math.isfinite(deviation)
                              else root_weight * offset - root_weight * center)
        terms.extend((root_weight * sigma, weighted_deviation))
    # Hypot avoids squaring large values. The lower bound protects subnormal sigmas.
    sigma = max(math.hypot(*terms), min(sigmas))
    if not math.isfinite(mean) or not math.isfinite(sigma):
        raise OverflowError("nonfinite mixture moments")
    return {"mean": mean, "sigma": sigma}
