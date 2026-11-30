---
name: vasp-convergence
description: Assess electronic SCF convergence, ionic relaxation, or MD completion from effective VASP settings and observed output. Use for reviewing OUTCAR and OSZICAR stopping evidence.
---

# VASP convergence

Recover the effective INCAR values and final electronic differences for each applicable step of the same run. Compare both absolute electronic differences against the positive `EDIFF` in eV. A step count at `NELM` alone cannot establish whether the electronic threshold was reached. `EDIFF=0` requests a fixed electronic step count. [VASP EDIFF](https://vasp.at/wiki/EDIFF) · [VASP NELM](https://vasp.at/wiki/NELM)

Apply `EDIFFG` during structure optimization with `IBRION=1,2,3`. Positive values bound the absolute total-energy change between the last two ionic steps. Negative values bound all applicable final force norms using the absolute threshold in eV/Å. Zero requests a step-count stop. MD with `IBRION=0` uses `NSW` for the planned trajectory length. Its forces and energies do not trigger `EDIFFG`. This review assesses stopping criteria and coverage of supplied electronic steps. A separate numerical study is needed to establish cutoff, k-point, or cell-size convergence. [VASP EDIFFG](https://vasp.at/wiki/EDIFFG) · [VASP IBRION](https://vasp.at/wiki/IBRION) · [VASP NSW](https://vasp.at/wiki/NSW)

## Local check

The checker returns one JSON object for each well-formed request. Invalid JSON, a non-object root, or a command usage error exits nonzero with a message on stderr.

Run `python scripts/check.py request.json` with one UTF-8 JSON object containing normalized observations.

| Field | Evidence |
| --- | --- |
| `incar` | Effective `IBRION`, `NSW`, `EDIFF` and, for relaxation, `EDIFFG`. Expand confirmed defaults before entering the tags. `IBRION=-1` selects static evidence. With `NSW=0/-1`, this check also treats the default mode and ordinary optimization algorithms as static. Explicit MD requires a positive `NSW` to establish completion. Explicit phonon, transition-state and interactive modes remain outside the checker. |
| `run_complete` | Set true only when the same run's captured output establishes its endpoint. Omit or set false for truncated excerpts, interruptions, or uncertain endpoints. |
| `electronic_steps` | List of objects with the 1-based integer `step`, a `complete` boolean establishing that the two changes are from the last iteration of that electronic loop, and numeric `energy_change_ev` and `band_energy_change_ev`. For a single static calculation use step 1. For a relaxation or MD, index the completed loops by ionic step and supply every expected loop to establish a pass. |
| `ionic` | For relaxation or MD, give `steps_done` as the observed count. For force relaxation supply `max_force_ev_per_angstrom` from the final complete force record using the degrees of freedom relevant to the run. For energy relaxation supply the final `energy_change_ev` between two completed ionic steps. |

The result reports `mode`, `electronic`, `ionic`, and `trajectory` for a well-formed request. Each applicable component reports `pass`, `fail`, or `unknown`. Inapplicable components report `not_applicable`. An observed failure on a completed component can establish an overall `fail` before the endpoint is known. A missing final observation, missing trajectory coverage, or a fixed-step policy yields `unknown` when no component has failed. An overall `pass` requires a known endpoint and all applicable checks to pass.

Include the source and VASP version when reporting decisions. If logs omit critical rows, request the missing records. A timing footer can establish output completion but adds no evidence about electronic or ionic thresholds. [VASP OUTCAR](https://vasp.at/wiki/OUTCAR) · [VASP terminal output](https://vasp.at/wiki/Terminal_output)
