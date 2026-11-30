---
name: tight-binding-analysis
description: Parse a complete Wannier90 seedname_hr.dat real-space tight-binding Hamiltonian and validate matrix dimensions, Wigner-Seitz degeneracies, and conjugate-transpose symmetry. Use before trusting a supplied Wannier tight-binding model.
---

# Tight-binding analysis

Use the complete `seedname_hr.dat` emitted by `write_hr`. Its first three lines are a comment, the number of Wannier functions `num_wann`, and the number of Wigner–Seitz points `nrpts`. The next block lists `nrpts` degeneracies in point order. Each of the following `nrpts` groups lists the `num_wann²` elements of one matrix using `R_x R_y R_z m n Re Im` records. The lattice coordinates are integers in the direct lattice basis and the matrix elements are energies in eV. [Wannier90 hr.dat format](https://wannier90.readthedocs.io/en/latest/user_guide/wannier90/files/#seedname_hrdat)

Translated matrix elements of a Hermitian Hamiltonian obey `H_mn(R) = conjugate(H_nm(-R))`. The same relation tests the on-site matrix at `R = 0`, including the reality of its diagonal. Check the unweighted matrix elements and the equality of degeneracies for opposite Wigner–Seitz points. [Wannier90 interpolation notes](https://wannier90.readthedocs.io/en/latest/user_guide/wannier90/notes_interpolations/)

## Local check

Run `python -I scripts/check.py input.json` with one UTF-8 JSON object.

| Field | Meaning |
| --- | --- |
| `hr_text` | Complete copied contents of `seedname_hr.dat` as a JSON string, including the comment and header |
| `tolerance_ev` | Optional finite nonnegative upper bound on the maximum complex residual magnitude in eV, default `1e-6` |

Truncated matrix groups, repeated lattice vectors, duplicate or out-of-range matrix indices, and nonpositive degeneracies yield `fail`. The `missing_pairs` field identifies supplied lattice vectors that lack an opposite partner. With valid paired matrices and degeneracies, `max_residual_ev` reports the maximum modulus of the residual. Equality with `tolerance_ev` passes. Missing or empty Hamiltonian text yields `unknown`.

Record the output's precision when selecting a tolerance. A `pass` establishes file structure and real-space Hermiticity to that tolerance. Band interpolation and comparison against reference eigenvalues require separate data, the appropriate Fourier convention, and any applicable `seedname_wsvec.dat` corrections. See [cases.json](cases.json). [Wannier90 wsvec.dat format](https://wannier90.readthedocs.io/en/latest/user_guide/wannier90/files/#seedname_wsvecdat)
