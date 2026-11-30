# A relaxation was reported as converged after the electronic loop

The task was to decide whether a VASP structural relaxation had converged.
The previous report found that the electronic SCF loop reached EDIFF and
then called the structure converged, even though the run exhausted NSW
without a confirmed ionic stopping condition.

Explain how to verify electronic and ionic convergence separately. For
relaxation, identify EDIFFG and its meaning, check direct output evidence
such as the ionic stopping message or final forces, and retain the existing
static-run guidance.
