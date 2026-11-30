---
name: vasp-input-review
description: Review normalized VASP input evidence for ordered POSCAR and POTCAR species consistency and per-species DFT+U settings, including Dudarev and linear response.
---

# VASP input review

Read the POSCAR species groups and counts in site order. Obtain one label per POTCAR dataset in concatenation order. Preserve repeated species groups when the calculation intentionally treats sites of the same element as distinct types. Resolve potential variants to their corresponding element or explicitly mapped group label before the check. For a POSCAR without species labels, use independent evidence of the intended group order. The POTCAR determines the species assigned to those groups by VASP. [VASP POSCAR](https://vasp.at/wiki/POSCAR) · [VASP POTCAR](https://vasp.at/wiki/POTCAR)

For DFT+U, expand INCAR repetitions such as `2*0` before populating the arrays. Use the effective settings from the source, including any defaults confirmed for that run. Inspect the intended correlated species and orbital against the calculation protocol. Array lengths and species order alone cannot establish that the chosen parameters are physically appropriate.

For a DFT+U band calculation using a fixed charge density with `ICHARG=11`, verify `LMAXMIX=4` for d states or `LMAXMIX=6` for f states when generating the source CHGCAR and reading it for the bands. The checker does not receive CHGCAR evidence. [VASP LDAU](https://vasp.at/wiki/LDAU) · [VASP ICHARG](https://vasp.at/wiki/ICHARG)

## Local check

The checker returns one JSON object for each well-formed request. Invalid JSON, a non-object root, or a command usage error exits nonzero with a message on stderr.

Run `python scripts/check.py request.json` from this skill folder, or pass the full script path. Give it one UTF-8 JSON object.

| Field | Evidence |
| --- | --- |
| `poscar_species`, `potcar_species` | Arrays of ordered, case-sensitive group labels. Repeated groups retain their positions. |
| `incar` | Object of normalized uppercase tags. Use a JSON boolean for `LDAU`. With DFT+U enabled, supply the expanded `LDAUL`, `LDAUU`, and `LDAUJ` arrays. `LDAUL` holds integers greater than or equal to `-1` and the other arrays hold finite numbers in eV. An omitted `LDAUTYPE` uses the documented default of 2. |
| `target_ldau_l` | Optional ordered list of intended orbital indices, including `-1` for groups without an on-site correction. Derive it independently from the study protocol to catch misplaced entries in otherwise valid arrays. |

The JSON result includes `status`, `issues`, `ldau_type`, and `species_parameters`. The interpreted rows retain species order. For `LDAUL=-1` the row only identifies the inactive group and orbital index. For type 2, `u_eff_ev` is `LDAUU - LDAUJ`. For type 3, `spin_up_potential_ev` and `spin_down_potential_ev` are separate applied perturbations and do not give a computed Hubbard U. Types 1 and 4 report U and J separately. [VASP LDAUTYPE](https://vasp.at/wiki/LDAUTYPE) · [VASP LDAUL](https://vasp.at/wiki/LDAUL) · [VASP LDAUU](https://vasp.at/wiki/LDAUU) · [VASP LDAUJ](https://vasp.at/wiki/LDAUJ)

`pass` establishes the checked ordering and tag consistency. `fail` identifies a conflict or invalid field. `unknown` identifies missing evidence. Cite the exact tags and species positions behind the result. Before comparing total energies, verify the same DFT+U functional and parameters were used in each run. [VASP LDAUTYPE](https://vasp.at/wiki/LDAUTYPE)
