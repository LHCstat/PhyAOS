---
name: vasp-error-recovery
description: Triage VASP stdout, stderr, and OUTCAR using attributable diagnostic evidence. Propose a bounded recovery check for an observed message while preserving the original calculation files.
---

# VASP error recovery

Review logs from one run or attempt at a time. Read the events leading up to the diagnostic, including the effective inputs, VASP version and any available termination state. Quote the concrete evidence with its source and line. A generic error, missing output, or repeated banner alone leaves the cause unresolved.

The helper recognizes the INCAR read-error signature and the fatal ZBRENT bracketing diagnostic. ZBRENT identifies an ionic line-search failure. Check earlier electronic convergence and forces before attributing it to a specific input setting or VASP version. BRMIX charge-mixing warnings and ZPOTRF overlap-factorization messages require subsequent output or termination evidence to assess the run. [VASP terminal output](https://vasp.at/wiki/Terminal_output) · [VASP support on ZBRENT](https://vasp.at/forum/viewtopic.php?t=20614) · [VASP support on BRMIX](https://vasp.at/forum/viewtopic.php?p=33271) · [VASP support on ZPOTRF](https://vasp.at/forum/viewtopic.php?t=19780)

Check the effective settings and change one factor at a time in a separate proposed attempt. Checkpoint compatibility depends on the job mode and restart settings. Preserve the original input and output files and tie each hypothesis to the matched evidence. This workflow reads the supplied request and prints a report. [VASP electronic convergence troubleshooting](https://vasp.at/wiki/Troubleshooting_electronic_convergence) · [VASP ISTART](https://vasp.at/wiki/ISTART) · [VASP restart files](https://vasp.at/wiki/Restart_and_output_files_cheat_sheet)

## Local check

The checker returns one JSON object for each well-formed request. Invalid JSON, a non-object root, or a command usage error exits nonzero with a message on stderr.

Run `python scripts/check.py request.json` with one UTF-8 JSON object. Supply `logs`, an array of objects with `source` as a nonempty label and `text` as literal log content. Optionally supply the positive integer `start_line` (default 1) and a boolean `complete` (default false), which should be true only for a complete captured log. The source is an attribution label and is never opened as a path.

The result returns `status`, `evidence`, and `next_checks`. Matches retain the source, original line number, and original text without the line terminator, together with the matched category and severity. `fail` indicates a matched fatal signature. `pass` means a complete log contains the recognized VASP timing footer and the supplied logs contain no matched warning or fatal signature. Review the actual SCF and ionic criteria to validate scientific convergence. `unknown` covers snippets without a decisive signature, incomplete captures, and unresolved diagnostic messages.
