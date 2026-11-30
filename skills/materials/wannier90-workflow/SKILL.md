---
name: wannier90-workflow
description: Check Wannier90 input band counts and full-mesh energy disentanglement windows for a target number of maximally localized Wannier functions. Use when reviewing num_wann, exclude_bands, or retained eigenvalues before Wannierisation.
---

# Wannier90 workflow

Use the target `num_wann` and the retained count from the same `seedname.mmn` as the eigenvalues in `seedname.eig`. `exclude_bands` specifies original one-based indices sent to the first-principles interface. The interface applies those exclusions before passing bands to Wannier90. Keep the original DFT count and retained count separately when recording provenance. [Wannier90 parameters](https://wannier90.readthedocs.io/en/latest/user_guide/wannier90/parameters/) · [Wannier90 files](https://wannier90.readthedocs.io/en/latest/user_guide/wannier90/files/)

Energy disentanglement uses the outer window to select candidate vectors and the frozen window to require exact inclusion of selected eigenstates. For a feasible rank at each k-point, the frozen count must be at most `num_wann` and the outer count at least `num_wann`. Equality at either limit is allowed. The windows count band states, including distinct states with equal eigenvalues. [Souza, Marzari, and Vanderbilt](https://doi.org/10.1103/PhysRevB.65.035109) · [Wannier90 implementation](https://github.com/wannier-developers/wannier90/blob/develop/src/disentangle.F90)

## Local check

Run `python -I scripts/check.py input.json` with one UTF-8 JSON object. The fields use effective energy bounds and eigenvalues from one spin channel or one spinor calculation, with a common energy zero.

| Field | Meaning |
| --- | --- |
| `num_wann` | Positive integer target number of Wannier functions |
| `num_bands` | Positive integer number of retained bands passed in the overlap file |
| `original_num_bands` | Optional original count before interface exclusions. When supplied, the checker compares the retained count with this count minus the length of `exclude_bands`. |
| `exclude_bands` | Optional array of distinct positive integers indexing original bands, default empty. Expand any ranges into explicit indices. |
| `outer_window_ev` | Optional inclusive pair `[lower, upper]` giving the effective `dis_win_min` and `dis_win_max`. Omit when the outer selection includes all retained states. |
| `frozen_window_ev` | Optional inclusive pair `[lower, upper]` giving the effective `dis_froz_min` and `dis_froz_max`. Omit when no energy-frozen window is active. |
| `eigenvalues_ev` | Array of k-point rows with exactly `num_bands` retained eigenvalues per row. For disentanglement, preserve the band order read from `seedname.eig` and verify energies are nondecreasing in that order. Provide all mesh rows to support a mesh-wide conclusion. |
| `dis_froz_proj`, `dis_spheres_num` | Optional effective projectability Boolean and sphere count. Active projectability or sphere restrictions require other evidence and return `unknown` for entangled bands. |

Resolve defaults before supplying bounds. For example, Wannier90 uses `dis_win_min` for an unset `dis_froz_min` when `dis_froz_max` is set. Keep explicit frozen bounds within explicit outer bounds for this preflight. When `num_wann` equals `num_bands`, the rank already matches and energy disentanglement does not apply. [Wannier90 disentanglement parameters](https://wannier90.readthedocs.io/en/latest/user_guide/wannier90/parameters/#disentanglement)

For active energy windows, missing eigenvalues give `unknown`. When supplied, the result counts each k-point in input order. Wannier90 reads the eigenvalues in band order and its window scan assumes ascending energies. Fix the source or extraction if a row has reordered bands. `violations` lists one-based row indices and their counts, while `checked_kpoints` reports the number evaluated. A `pass` establishes rank feasibility for the supplied evidence. Assess localization, projection quality, and interpolation accuracy using their own evidence. See [cases.json](cases.json) and the [Wannier90 file reader](https://github.com/wannier-developers/wannier90/blob/develop/src/readwrite.F90).
