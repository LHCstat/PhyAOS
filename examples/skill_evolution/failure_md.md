# An updated draft applied EDIFFG to molecular dynamics

An early revised Skill described its ionic criterion as applying to both
relaxation and molecular dynamics whenever NSW was positive. VASP treats
these run types differently. When IBRION = 0, the run is molecular dynamics.
EDIFFG does not apply to molecular dynamics.

In the revised instructions, distinguish static jobs, structural
optimization, and molecular dynamics before interpreting convergence.
Describe a negative EDIFFG as a threshold on all ionic force norms for
structural optimization. Do not use the electronic EDIFF check as an
ionic stopping criterion.
