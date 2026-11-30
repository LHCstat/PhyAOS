---
name: defect-formation-energy
description: Use when reconstructing or auditing point-defect formation energies from supplied pristine and defective supercell energies, especially atom exchange signs and charged-defect corrections.
---

# Defect formation energy

Calculate $E_f=E_{def}-E_{bulk}-\sum_i n_i\mu_i+q(E_{VBM}+E_F)+q\Delta V+E_{corr}$ with positive $n_i$ for an atom added to the cell and negative $n_i$ for an atom removed. A neutral oxygen vacancy has $n_O=-1$, so the reservoir contribution is $+\mu_O$. Positive charge corresponds to electrons removed. The Fermi energy is relative to the bulk VBM.

Use corresponding pristine and defect supercells with consistent electronic-structure settings and energy references. Verify that each chemical potential uses the same reservoir convention and growth conditions as the reported result. For nonzero charge, document the VBM reference, alignment convention, and correction provenance. A correction that bundles potential alignment already contains the alignment contribution. In that mode the script omits the separate $q\Delta V$ term.

## Input and result

Run `python -I scripts/check.py input.json` with one UTF-8 JSON object. All energy values are in eV. See [cases.json](cases.json) for neutral and charged examples.

| Field | Meaning |
| --- | --- |
| `bulk_energy_ev`, `defect_energy_ev` | Total energies of the corresponding supercells |
| `atom_change_convention` | The string `added-positive` |
| `atom_changes` | Species mapped to signed integers. The counts are defect minus bulk. |
| `chemical_potentials_ev` | Chemical potential per atom for every species with a nonzero count |
| `charge` | Signed integer charge in units of elementary charge |
| `charge_terms` | Required for nonzero charge and omitted for neutral defects |
| `reported_formation_energy_ev`, `tolerance_ev` | Optional independent comparison and its required nonnegative absolute tolerance |

The `charge_terms` object contains `vbm_ev`, `fermi_from_vbm_ev`, `correction_ev`, `vbm_reference`, `correction_reference`, `alignment_reference`, and Boolean `alignment_included`. Use nonempty reference strings that identify the calculation artifact or method and its energy or potential reference. With `alignment_included: false`, also supply `alignment_ev` with the sign that enters the equation as $+q\Delta V$. With `alignment_included: true`, omit `alignment_ev`.

`pass` returns `formation_energy_ev` and its signed contributions. `fail` identifies a conflicting convention, malformed value, duplicate alignment, or disagreement beyond the supplied tolerance. `unknown` identifies missing evidence. The check compares the exact difference of the supplied decimal values to the inclusive tolerance before rounding the output. Assess reservoir stability, supercell convergence, and correction applicability from their supporting calculations.

The GPAW tutorial explains the electron reservoir and the two electrostatic correction terms. The original FNV paper derives the correction for periodically repeated charged defects. [GPAW charged-defect tutorial](https://gpaw.readthedocs.io/tutorialsexercises/energetics/defects/defects.html) · [Freysoldt, Neugebauer and Van de Walle](https://doi.org/10.1103/PhysRevLett.102.016402)
