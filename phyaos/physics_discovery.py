"""Fit energy laws from periodic structures with a separate supercell-family holdout."""

from collections import defaultdict
import math

from .autoresearch import json_digest, numeric_score
from .physics_descriptors import DESCRIPTOR_UNITS, comparison_geometry, describe_structure, same_cell_geometry
from .physics_models import fit_models, fit_reference_model, predict_model


ELECTRONIC_UNITS = {
    "crystal_field_splitting_ev": "eV",
    "magnetic_moment_mu_b": "mu_B",
    "hopping_ev": "eV",
}


def identifier(value, field):
    if not isinstance(value, str) or not value or value != value.strip():
        raise ValueError(f"{field} must be nonempty text without leading or trailing space")
    return value


def energy(value, field):
    if not numeric_score(value):
        raise ValueError(f"{field} must be a finite number")
    return float(value)


def partitions(samples):
    if not isinstance(samples, list) or not samples:
        raise ValueError("samples must be a nonempty array")
    splits = {"train": [], "holdout": []}
    group_splits = {}
    geometry_groups = defaultdict(list)
    orbit_groups = {}
    seen = set()
    for row in samples:
        if not isinstance(row, dict):
            raise ValueError("Each sample must be an object")
        name = identifier(row.get("id"), "sample id")
        group = identifier(row.get("group"), f"{name} group")
        split = row.get("split")
        if split not in ("train", "holdout"):
            raise ValueError(f"{name} split must be train or holdout")
        if name in seen:
            raise ValueError(f"Duplicate sample id {name!r}")
        seen.add(name)
        if group_splits.setdefault(group, split) != split:
            raise ValueError(f"Supercell group {group!r} occurs in both train and holdout")
        if "configuration_orbit" in row:
            orbit = identifier(row["configuration_orbit"], f"{name} configuration_orbit")
            if orbit_groups.setdefault(orbit, group) != group:
                raise ValueError(f"configuration_orbit {orbit!r} occurs in distinct supercell groups")
        try:
            signature, positions = comparison_geometry(row.get("structure"))
        except ValueError as error:
            raise ValueError(f"{name}: {error}") from error
        for prior_group, prior_split, prior in geometry_groups[signature]:
            if prior_group != group and same_cell_geometry(positions, prior):
                boundary = "both train and holdout" if split != prior_split else f"multiple {split} groups"
                raise ValueError(f"Same supplied structure for {name!r} occurs in {boundary}")
        geometry_groups[signature].append((group, split, positions))
        splits[split].append(row)
    training_groups = sorted(group for group, split in group_splits.items() if split == "train")
    if len(training_groups) < 2 or not splits["holdout"]:
        raise ValueError("Provide at least two training supercell groups and a distinct holdout group")
    return splits, training_groups


def feature_mapping(sample, settings, electronic):
    try:
        structure = sample.get("structure")
        if not isinstance(structure, dict):
            raise ValueError("structure must be an object")
        features = describe_structure(structure, settings)
        values = sample.get("electronic", {})
        if not isinstance(values, dict) or values.keys() != set(electronic):
            raise ValueError("electronic must supply exactly the declared electronic_features")
        features.update({name: energy(values[name], name) for name in electronic})
    except ValueError as error:
        raise ValueError(f"{sample['id']}: {error}") from error
    return features


def model_predictions(model, vectors, names):
    values = [float(value) for value in predict_model(model, vectors, names)]
    if len(values) != len(vectors) or not all(map(numeric_score, values)):
        raise ValueError("Candidate model failed to yield finite predictions for all supplied structures")
    return values


def rmse(residuals):
    maximum = energy(max(map(abs, residuals)), "maximum residual")
    if maximum == 0:
        return 0.0
    return maximum * math.sqrt(math.fsum((error / maximum) ** 2 for error in residuals) / len(residuals))


def evaluate_holdout(selected, baseline, rows, actual, matrix, names):
    baseline_predictions = model_predictions(baseline, matrix, names)
    baseline_residuals = [prediction - target for prediction, target in
                          zip(baseline_predictions, actual, strict=True)]
    result = {
        "groups": sorted({row["group"] for row in rows}),
        "intercept_rmse_ev": rmse(baseline_residuals),
    }
    try:
        predictions = model_predictions(selected, matrix, names)
        residuals = [prediction - target for prediction, target in zip(predictions, actual, strict=True)]
        score = rmse(residuals)
    except ValueError as error:
        return {"status": "failed", **result, "error": str(error), "rmse_ev": None}
    by_group = defaultdict(list)
    observations = []
    for row, target, prediction, residual in zip(rows, actual, predictions, residuals, strict=True):
        by_group[row["group"]].append(residual)
        observations.append({
            "id": row["id"], "group": row["group"], "energy_ev": target,
            "prediction_ev": prediction, "residual_ev": residual,
        })
    return {
        "status": "evaluated", **result,
        "rmse_ev": score,
        "improves_over_intercept": score < result["intercept_rmse_ev"],
        "rmse_by_group_ev": {group: rmse(by_group[group]) for group in sorted(by_group)},
        "predictions": observations,
    }


def outside_range(value, lower, upper):
    return (value < lower and not math.isclose(value, lower, rel_tol=1e-12, abs_tol=1e-12)
            or value > upper and not math.isclose(value, upper, rel_tol=1e-12, abs_tol=1e-12))


def rank_followups(rows, sample_ids, settings, electronic, models, train, names, phase):
    if not isinstance(rows, list):
        raise ValueError("candidate_configurations must be an array")
    minimum, maximum = {}, {}
    for name in names:
        values = [row[name] for row in train]
        minimum[name], maximum[name] = min(values), max(values)
    seen = set(sample_ids)
    candidates = []
    for row in rows:
        if not isinstance(row, dict) or "energy_ev" in row:
            raise ValueError("Candidate configurations must be unlabeled objects")
        name = identifier(row.get("id"), "candidate id")
        if row.get("feature_phase", phase) != phase:
            raise ValueError(f"{name} feature_phase must match the training feature_phase")
        if name in seen:
            raise ValueError(f"Duplicate configuration id {name!r}")
        seen.add(name)
        features = feature_mapping(row, settings, electronic)
        matrix = [[features[feature] for feature in names]]
        values = []
        unavailable = []
        for index, model in enumerate(models):
            try:
                prediction = model_predictions(model, matrix, names)[0]
            except ValueError:
                unavailable.append(index)
            else:
                values.append({"model_index": index, "energy_ev": prediction})
        energies = [item["energy_ev"] for item in values]
        spread = energy(max(energies) - min(energies), "prediction spread") if len(energies) >= 2 else None
        candidates.append({
            "id": name,
            "model_predictions": values,
            "unavailable_model_indices": unavailable,
            "prediction_spread_ev": spread,
            "outside_training_features": [
                feature for feature in names
                if outside_range(features[feature], minimum[feature], maximum[feature])
            ],
        })
    return sorted(candidates, key=lambda row: (
        row["prediction_spread_ev"] is None, -(row["prediction_spread_ev"] or 0), row["id"],
    ))


def cluster_design(spec, rows):
    if not isinstance(spec, dict):
        raise ValueError("cluster_expansion must be an object")
    source = identifier(spec.get("source"), "cluster_expansion source")
    columns = spec.get("columns")
    if not isinstance(columns, list) or not 1 <= len(columns) <= 16:
        raise ValueError("cluster_expansion must declare between 1 and 16 columns")
    names = tuple(identifier(name, "cluster_expansion column") for name in columns)
    if len(set(names)) != len(names):
        raise ValueError("cluster_expansion columns must be distinct")
    matrix = []
    for row in rows:
        values = row.get("cluster_correlations")
        if not isinstance(values, list) or len(values) != len(names):
            raise ValueError(f"{row['id']} must supply one cluster correlation per declared column")
        matrix.append([energy(value, f"{row['id']} cluster correlation") for value in values])
    return source, names, matrix


def evaluate_comparisons(dataset, train, holdout, train_x, train_y, holdout_x, holdout_y, names, units, baseline):
    groups = [row["group"] for row in train]
    references = {
        "distance": ("vacancy_pair_inverse_square_mean",),
        "local_structure": (
            "local_ni_o_ni_angle_mean", "local_ni_coordination_mean", "local_ni_o_bond_length_distortion_mean",
        ),
    }
    models = {"intercept": baseline}
    for label, features in references.items():
        models[label] = fit_reference_model(train_x, train_y, groups, names, units, features)
    comparison = {
        label: {"model": model, "holdout": evaluate_holdout(model, baseline, holdout, holdout_y, holdout_x, names)}
        for label, model in models.items()
    }
    if "cluster_expansion" in dataset:
        source, cluster_names, matrix = cluster_design(dataset["cluster_expansion"], [*train, *holdout])
        cluster_units = dict.fromkeys(cluster_names, "1")
        model = fit_reference_model(matrix[:len(train)], train_y, groups, cluster_names, cluster_units, cluster_names)
        comparison["cluster_expansion"] = {
            "source": source, "columns": cluster_names, "model": model,
            "holdout": evaluate_holdout(model, baseline, holdout, holdout_y, matrix[len(train):], cluster_names),
        }
    else:
        comparison["cluster_expansion"] = {"status": "unavailable", "reason": "No frozen cluster correlations supplied"}
    return comparison


def discover(dataset, *, max_terms=3, backend="sparse", seed=0):
    if not isinstance(dataset, dict):
        raise ValueError("Dataset must be a JSON object")
    reference = identifier(dataset.get("target_reference"), "target_reference")
    provenance = dataset.get("provenance", {})
    source = provenance.get("source", {}) if isinstance(provenance, dict) else {}
    classification = source.get("classification", "unverified") if isinstance(source, dict) else "unverified"
    if classification not in ("synthetic", "real", "unverified"):
        raise ValueError("source classification must be synthetic, real, or unverified")
    settings = dataset.get("descriptor_settings", {})
    if not isinstance(settings, dict):
        raise ValueError("descriptor_settings must be an object")
    electronic = dataset.get("electronic_features", [])
    if (not isinstance(electronic, list) or not all(
        isinstance(name, str) and name in ELECTRONIC_UNITS for name in electronic
    ) or len(set(electronic)) != len(electronic)):
        raise ValueError("electronic_features must list distinct supported descriptor names")
    units = {**DESCRIPTOR_UNITS, **{name: ELECTRONIC_UNITS[name] for name in electronic}}
    names = tuple(units)
    splits, train_groups = partitions(dataset.get("samples"))
    train, holdout = splits["train"], splits["holdout"]
    phase = dataset.get("feature_phase", "unknown")
    if phase not in ("initial", "relaxed", "unknown") or any(
        row.get("feature_phase", phase) != phase for row in [*train, *holdout]
    ):
        raise ValueError("feature_phase must declare one consistent initial, relaxed, or unknown geometry stage")

    train_features = [feature_mapping(row, settings, electronic) for row in train]
    train_y = [energy(row.get("energy_ev"), f"{row['id']} energy_ev") for row in train]
    train_x = [[features[name] for name in names] for features in train_features]
    models = fit_models(
        train_x,
        train_y, [row["group"] for row in train], names, units,
        max_terms=max_terms, backend=backend, seed=seed,
    )
    selected = models[0]
    baseline = next(model for model in models if model["backend"] == "intercept")

    holdout_features = [feature_mapping(row, settings, electronic) for row in holdout]
    holdout_y = [energy(row.get("energy_ev"), f"{row['id']} energy_ev") for row in holdout]
    holdout_x = [[features[name] for name in names] for features in holdout_features]
    report = {
        "schema_version": 1,
        "dataset_sha256": json_digest(dataset),
        "data_classification": classification,
        "target": {"unit": "eV", "reference": reference},
        "feature_units": units,
        "feature_phase": phase,
        "descriptor_settings": settings,
        "train_groups": train_groups,
        "train_count": len(train),
        "models": models,
        "selected": selected,
        "holdout": evaluate_holdout(selected, baseline, holdout, holdout_y, holdout_x, names),
        "model_comparison": evaluate_comparisons(
            dataset, train, holdout, train_x, train_y, holdout_x, holdout_y, names, units, baseline,
        ),
        "followup_configurations": rank_followups(
            dataset.get("candidate_configurations", []), [row["id"] for row in dataset["samples"]],
            settings, electronic, models, train_features, names, phase,
        ),
    }
    cases = {
        "train": {"inputs": train_features, "targets": train_y},
        "holdout": {"inputs": holdout_features, "targets": holdout_y},
    }
    return report, cases
