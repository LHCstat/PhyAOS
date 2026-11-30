---
name: cluster-expansion
description: Use when auditing a cluster-expansion training and holdout split or comparing supplied holdout energies after unit and cell-size normalization.
---

# Cluster expansion

Assign groups before training so related configurations stay within a single partition. Choose groups that match the intended generalization claim, such as parent supercell families, orbits of equivalent configurations, or held-out composition ranges. An identical structure ID across partitions is a conflict even if the group labels differ.

Put the reference and predicted energies on the same target and reference scale. Check that atomic counts describe the normalization used by the fit, especially for models on lattices with vacant sites. Audit supplied predictions from a fixed model and a held-out set. If the model, hyperparameters, or thresholds were selected using this set, obtain a fresh independent set before using the errors as a generalization estimate.

## Input and result

Run `python -I scripts/check.py input.json` with one UTF-8 JSON object. See [cases.json](cases.json) for energy records from two cell sizes and overlapping group labels.

| Field | Meaning |
| --- | --- |
| `training`, `holdout` | Nonempty arrays of objects with `id` and `group` strings. IDs are unique within each partition. |
| `reference_energy`, `predicted_energy` | Required numeric fields for each holdout record |
| `energy_unit` | Shared unit for both energies in all records. Use `eV/cell`, `eV/atom`, or `meV/atom`. |
| `atom_count` | Required positive integer for each holdout record when the input unit is `eV/cell` |
| `energy_reference` | Text identifying the shared energy target and reference, such as mixing energy relative to the same end members |
| `thresholds_mev_per_atom` | One or both nonnegative acceptance limits, `rmse` and `max_abs_error` |

Normalize each holdout residual to meV/atom before calculating equally weighted per-structure `rmse_mev_per_atom` and `max_abs_error_mev_per_atom`. `pass` indicates disjoint supplied IDs and groups and errors within all supplied limits. The acceptance comparison uses the supplied decimal values and inclusive limits before rounding the output. `fail` reports leakage, invalid supplied values, or exceeded metrics. `unknown` reports missing evidence. Group quality, model convergence and physical accuracy beyond the supplied validation set require supporting evidence.

The icet workflow distinguishes fitting and prediction, and its cutoff-selection example reports validation RMSE in meV/atom. GroupKFold documents the non-overlapping group rule used here for a supplied split. [icet workflow](https://icet.materialsmodeling.org/dev/get_started/workflow.html) · [icet validation metrics](https://icet.materialsmodeling.org/advanced_topics/training_cutoffs_selection.html) · [scikit-learn GroupKFold](https://scikit-learn.org/stable/modules/generated/sklearn.model_selection.GroupKFold.html)
