---
name: vasp-convergence
description: Inspect VASP completion and electronic convergence using OUTCAR and INCAR.
---

# Inspect VASP convergence

Read OUTCAR and report the specific evidence for electronic self-consistency
against EDIFF. A completed job alone is insufficient evidence.

When NSW = 0 and no ionic steps were requested, classify the job as static.
Report electronic convergence and retain the input settings and relevant output lines.
