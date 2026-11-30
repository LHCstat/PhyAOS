---
name: scientific-validation
description: Evaluate supplied numerical refinement evidence for one materials observable against an explicit absolute tolerance. Use for a cutoff, k-point, or other one-parameter convergence series.
---

# Numerical convergence

Identify the observable used in the scientific conclusion and its units. Gather comparable values for a series that changes a single refinement parameter. Verify from the calculation records that other settings, geometry conventions, and normalization match and that individual results are suitable for comparison. For a plane-wave cutoff study the basis changes with `ENCUT`. For a k-point study precision depends on the system and smearing scheme. [VASP ENCUT](https://vasp.at/wiki/ENCUT) · [VASP k-point and smearing guidance](https://vasp.at/wiki/Number_of_k_points_and_method_for_smearing)

## Local check

Run `python -I scripts/check.py input.json` with one UTF-8 JSON object. The check uses one scalar series and a tolerance selected for the observable.

| Field | Meaning |
| --- | --- |
| `quantity` | Nonempty observable name, such as energy per atom, band gap, or maximum force |
| `units` | Nonempty label for the observable and the absolute tolerance, such as `eV/atom` |
| `refinement_parameter` | Nonempty label for a refinement parameter or ranking, including its units when applicable |
| `metric` | `max_abs_to_finest` |
| `tolerance` | Finite nonnegative upper limit on the absolute difference, in `units` |
| `points` | Ordered array of objects with finite numeric `level` and `value`. Levels must strictly increase from coarse to fine. For a decreasing physical spacing, use an increasing inverse spacing and label it accordingly. |

The metric takes the maximum absolute difference between each of the two levels immediately preceding the finest and the finest value. Three distinct levels are required. `pass` means `observed_difference` is at or below the tolerance for these levels. `fail` reports an exceeded tolerance or invalid evidence. Missing fields or fewer than three distinct refinements give `unknown` when the input is otherwise valid. The script preserves decimal precision for the threshold comparison and emits numeric summary fields.

Report the tested range, the finest level, the observed difference, units, and tolerance. The result quantifies stability on the supplied grid. Convergence outside that grid and the uncertainty of the scientific conclusion require additional evidence. See [cases.json](cases.json).
