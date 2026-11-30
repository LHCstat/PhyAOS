---
name: slurm-management
description: Interpret user-provided Slurm sacct job and step records for scheduler completion, failure, and missing evidence. Use for read-only triage of copied State, ExitCode, and DerivedExitCode values.
---

# Slurm accounting interpretation

Use copied accounting data for a single job attempt on a single cluster. An allocation row expresses whole-job status. Child rows describe the batch script, named steps or individual `srun` invocations. Read `ExitCode` as `exit_status:signal`. In a batch job the job's exit status is the batch script's exit status, so inspect any copied step records and the derived exit code as well. `DerivedExitCode` summarizes step exits and can be edited in accounting. [Slurm sacct](https://slurm.schedmd.com/sacct.html) · [Slurm job exit codes](https://slurm.schedmd.com/job_exit_code.html)

## Local check

Run `python -I scripts/check.py input.json` with one UTF-8 JSON object. The helper reads the supplied file locally and makes no scheduler or cluster calls.

| Field | Meaning |
| --- | --- |
| `job_id` | Complete allocation `JobID` string, including the array index or heterogeneous component when relevant |
| `records` | Copied rows as JSON objects with `JobID`, `State` and `ExitCode` string values. Include `DerivedExitCode` when present. Preserve blank or unavailable evidence. |

The checker selects the exact allocation and any rows with its dot-delimited step suffix. A reported failure state, a nonzero exit status, or a nonzero signal yields `fail` and identifies the affected rows in `failed_records`. A `pass` requires the allocation and every supplied step to show `COMPLETED` and `0:0`, with no conflicting derived code. Missing allocation evidence, ambiguous repeated IDs, active states, or unreadable fields yield `unknown` without a known failure. A trailing `+` signals clipped information. If a clipped ID could belong to the selected allocation or a step, the checker gives `unknown` and lists the affected `truncated_ids` unless a full ID establishes failure. Copy full records using a sufficiently wide field or parsable output. A clipped state can still establish failure if its base name is fully visible, as in `CANCELLED+`. [Slurm job state codes](https://slurm.schedmd.com/job_state_codes.html) · [Slurm sacct accounting fields](https://slurm.schedmd.com/sacct.html#SECTION_JOB-ACCOUNTING-FIELDS) · [Slurm field formatter](https://github.com/SchedMD/slurm/blob/master/src/common/print_fields.c)

Report the job ID, states and exit-code evidence. A scheduler `pass` is limited to copied rows. The application output is the evidence for a completed calculation and its scientific convergence. See [cases.json](cases.json).
