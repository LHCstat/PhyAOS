"""Read-only evidence adapters for symbolic, materials, and scheduler observations."""

from copy import deepcopy
from datetime import datetime
from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path
import re


_OBSERVATION_TIME = re.compile(
    r"([0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2})"
    r"(?:(:[0-9]{2})(?:[.,]([0-9]+))?)?(Z|[+-](?:[01][0-9]|2[0-3])(?::?[0-5][0-9])?)"
)
_IN_PROGRESS = {
    "COMPLETING", "CONFIGURING", "EXPEDITING", "PENDING", "POWER_UP_NODE",
    "REQUEUED", "REQUEUE_FED", "REQUEUE_HOLD", "RESIZING", "RESV_DEL_HOLD",
    "RUNNING", "SIGNALING", "SPECIAL_EXIT", "STAGE_OUT", "STOPPED", "SUSPENDED",
}


def symbolic_fhs_checks() -> dict:
    """Check fixed identities of the paper's three-band Landau-gauge Hamiltonian."""
    from sympy import I, Matrix, cos, exp, expand_trig, pi, simplify, symbols, trace, zeros

    k_x, k_y, t = symbols("k_x k_y t", real=True)
    d1, d2, d3 = (-2 * t * cos(k_y - 2 * pi * site / 3) for site in (1, 2, 3))
    hamiltonian = Matrix([
        [d1, -t, -t * exp(-3 * I * k_x)],
        [-t, d2, -t],
        [-t * exp(3 * I * k_x), -t, d3],
    ])
    adjoint_residual = (hamiltonian - hamiltonian.H).applyfunc(simplify)
    trace_residual = simplify(expand_trig(trace(hamiltonian)))
    checks = {"hermiticity": adjoint_residual == zeros(3), "trace": trace_residual == 0}
    return {
        "classification": "symbolic_algebra",
        "status": "pass" if all(checks.values()) else "fail",
        "source": "https://arxiv.org/html/cond-mat/0503172v2",
        "model": {"name": "Hofstadter", "flux": "1/3", "dimension": 3, "gauge": "Landau x"},
        "checks": checks,
        "residuals": {
            "hermiticity": [[str(entry) for entry in row] for row in adjoint_residual.tolist()],
            "trace": str(trace_residual),
        },
    }


def materials_evidence(dataset: dict) -> dict:
    """Report Project 13's sparse fit and holdout scores for a supplied dataset."""
    from .physics_discovery import discover

    report, _ = discover(dataset)
    return {
        "classification": "supplied_dataset_analysis",
        "dataset_sha256": report["dataset_sha256"],
        "target": report["target"],
        "selected_model": report["selected"],
        "train_groups": report["train_groups"],
        "train_count": report["train_count"],
        "holdout": report["holdout"],
    }


def _slurm_checker():
    try:
        from ._slurm_checker.check import check
    except ModuleNotFoundError as error:
        if error.name != f"{__package__}._slurm_checker":
            raise
        path = Path(__file__).resolve().parents[1] / "skills/materials/slurm-management/scripts/check.py"
        spec = spec_from_file_location("_phyaos_slurm_check", path)
        module = module_from_spec(spec)
        spec.loader.exec_module(module)
        return module.check
    return check


def _observation_time(value: object) -> tuple[datetime, str]:
    match = _OBSERVATION_TIME.fullmatch(value) if isinstance(value, str) else None
    if match is None:
        raise ValueError("observed_at must be an ISO-8601 timestamp with a time zone")
    minutes, seconds, fraction, offset = match.groups()
    try:
        time = datetime.fromisoformat(minutes + (seconds or "") + offset)
    except ValueError as error:
        raise ValueError(f"Invalid observed_at timestamp {value!r}") from error
    # Compare whole seconds across time zones, then fraction digits without rounding.
    return time, (fraction or "").rstrip("0")


def _observation_status(result: dict) -> str:
    if result["status"] == "pass":
        return "scheduler_completed"
    if result["status"] == "fail":
        return "failed"
    if "unresolved_records" in result and result.get("job_state") in _IN_PROGRESS:
        return "pending"
    return "unknown"


def slurm_observations(payload: dict) -> dict:
    """Interpret a time-ordered history of copied accounting rows for one allocation."""
    if not isinstance(payload, dict):
        raise ValueError("Slurm observation input must be a JSON object")
    observations = payload.get("observations")
    if not isinstance(observations, list) or not observations:
        raise ValueError("observations must be a nonempty array of copied accounting snapshots")

    check = _slurm_checker()
    job_id = payload.get("job_id")
    history = []
    previous = None
    for observation in observations:
        if not isinstance(observation, dict):
            raise ValueError("Each observation must be a JSON object")
        observed_at = observation.get("observed_at")
        observed_time = _observation_time(observed_at)
        if previous is not None and observed_time <= previous:
            raise ValueError("observed_at timestamps must be strictly increasing")
        previous = observed_time

        records = deepcopy(observation.get("records"))
        result = check({"job_id": job_id, "records": records})
        history.append({
            "observed_at": observed_at,
            "records": records,
            "status": _observation_status(result),
            "checker_result": result,
        })
    return {
        "classification": "copied_scheduler_evidence",
        "job_id": job_id,
        "observations": history,
        "latest": history[-1],
    }
