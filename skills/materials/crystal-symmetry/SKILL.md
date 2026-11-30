---
name: crystal-symmetry
description: Use when verifying supplied symmetry operations, periodic site mappings, or species-preserving site permutations of a decorated crystal cell.
---

# Crystal symmetry

Check the candidate operation $x'=Rx+t$ in fractional coordinates of the same fully periodic cell. A lattice isometry requires an integer $R$ with determinant of magnitude one and preservation of the lattice metric $G$. The decorated basis also requires a one-to-one mapping of sites of identical species under periodic boundary conditions.

Use a consistent cell setting and origin for the lattice vectors, fractional coordinates and operations. The checker audits each supplied operation independently. Space-group identification, group completeness, magnetic operations and Wyckoff assignment require additional evidence or dedicated tools.

## Input and result

Run `python -I scripts/check.py input.json` with one UTF-8 JSON object. See [cases.json](cases.json) for a periodic half-translation and a skew hexagonal cell.

| Field | Meaning |
| --- | --- |
| `lattice_angstrom` | Three Cartesian lattice vectors in angstroms, as matrix rows |
| `sites` | Ordered array of objects with a nonempty `species` label and a three-component `fractional` coordinate |
| `operations` | Array of objects with a three-by-three integer `rotation` and three-component fractional `translation` |
| `fractional_tolerance` | Componentwise absolute positional tolerance modulo one, default $10^{-6}$ |
| `metric_relative_tolerance` | Tolerance on each metric entry, scaled by the product of the two relevant basis lengths, default $10^{-8}$ |

The positional tolerance is fractional along each periodic axis. For a Cartesian-distance criterion in angstroms, use a separately defined matching method that accounts for the cell geometry. An operation with competing same-species targets within tolerance gives `unknown`. A violated lattice metric, absent site image, or non-bijective mapping gives `fail`. A `pass` returns `site_permutations` in operation order. Entry `permutation[i]` is the zero-based site index to which site `i` maps.

Spglib documents the input-cell basis and its fractional operation convention. The dataset API addresses a distinct task of assigning a space group. [Spglib symmetry API](https://spglib.readthedocs.io/en/v2.8.0/api/autodoc/spglib.spg.html#spglib.spg.get_symmetry)
