"""Verify Hofstadter FHS evidence independently using spectral projectors.

Read a qualification request from stdin with ``python -m phyaos.fhs_evaluator``.
The stdout verdict has the same schema for successful and rejected evidence.
"""

import json
import math
import sys

import numpy as np


_TOPOLOGICAL_COUNTS = {"paper": [1, -2, 1], "reversed_boundary": [-1, 2, -1], "atomic": [0, 0, 0]}
_FIGURE_MESHES = {(3, 9), (9, 27)}
_ABSOLUTE_TOLERANCE = 1e-8
_ROUND_OFF = 32 * np.finfo(float).eps


def _reference(mesh, variant):
    """Reconstruct the Hamiltonian and Wilson loops of arXiv:cond-mat/0503172v2."""
    nx, ny = mesh
    hamiltonians = np.zeros((nx, ny, 3, 3), dtype=complex)
    sites = np.arange(3)
    if variant == "atomic":
        hamiltonians[..., sites, sites] = [-2, 0, 2]
    else:
        kx = (math.tau / 3) * np.arange(nx) / nx
        ky = math.tau * np.arange(ny) / ny
        diagonal = -2 * np.cos(ky[:, None] - (math.tau / 3) * (sites + 1))
        hamiltonians[..., sites, sites] = diagonal
        hamiltonians[..., sites[:-1], sites[1:]] = -1
        hamiltonians[..., sites[1:], sites[:-1]] = -1
        boundary = -np.exp(-3j * kx)
        if variant == "reversed_boundary":
            boundary = boundary.conjugate()
        hamiltonians[..., 0, 2] = boundary[:, None]
        hamiltonians[..., 2, 0] = boundary.conjugate()[:, None]

    energies = np.linalg.eigvalsh(hamiltonians)
    min_gap = float(np.diff(energies, axis=-1).min())
    if min_gap <= _ROUND_OFF:
        raise ValueError("reference bands have no resolvable direct gap")

    # The Lagrange polynomial for a simple eigenvalue gives its rank-one projector.
    identity = np.eye(3)
    shifted = hamiltonians[..., None, :, :] - energies[..., :, None, None] * identity
    projectors = np.empty_like(shifted)
    for band, (a, b) in enumerate(((1, 2), (0, 2), (0, 1))):
        denominator = (energies[..., band] - energies[..., a]) * (energies[..., band] - energies[..., b])
        projectors[..., band, :, :] = (shifted[..., a, :, :] @ shifted[..., b, :, :]) / denominator[..., None, None]

    east = np.roll(projectors, -1, axis=0)
    north = np.roll(projectors, -1, axis=1)
    northeast = np.roll(east, -1, axis=1)
    squared_east = np.einsum("...ij,...ji->...", projectors, east).real
    squared_north = np.einsum("...ij,...ji->...", projectors, north).real
    min_squared_overlap = np.minimum(squared_east, squared_north).min(axis=(0, 1))
    if np.any(min_squared_overlap <= _ROUND_OFF):
        raise ValueError("reference mesh has a singular or numerically unresolved link overlap")

    # Trace(P00 P10 P11 P01) has the phase of the oriented product in Eq. (8).
    loops = np.trace(projectors @ east @ northeast @ north, axis1=-2, axis2=-1)
    phases = np.angle(loops)
    phases[phases == -math.pi] = math.pi
    return phases, min_gap, np.sqrt(np.minimum(min_squared_overlap, 1.0))


def _object(value, label):
    if not isinstance(value, dict):
        raise ValueError(f"{label} must be an object")
    return value


def _mesh(value, label):
    if not isinstance(value, list) or len(value) != 2 or any(type(n) is not int or n < 1 for n in value):
        raise ValueError(f"{label} must be a pair of positive integers")
    return tuple(value)


def _case_map(records, label):
    if not isinstance(records, list) or not records:
        raise ValueError(f"{label} must be a nonempty array")
    by_id = {}
    for index, record in enumerate(records):
        case_id = _object(record, f"{label}[{index}]").get("id")
        if not isinstance(case_id, str) or not case_id.strip():
            raise ValueError(f"{label}[{index}].id must be a nonempty string")
        if case_id in by_id:
            raise ValueError(f"{label} has duplicate case id {case_id!r}")
        by_id[case_id] = record
    return by_id


def _variant(value, label):
    if not isinstance(value, str) or value not in _TOPOLOGICAL_COUNTS:
        raise ValueError(f"{label} must be paper, reversed_boundary, or atomic")
    return value


def _numbers(value, shape, label):
    """Check the original JSON types and shape before NumPy can coerce them."""
    if shape:
        if not isinstance(value, list) or len(value) != shape[0]:
            raise ValueError(f"{label} must be an array of length {shape[0]}")
        for index, item in enumerate(value):
            _numbers(item, shape[1:], f"{label}[{index}]")
        return
    if type(value) in (int, float):
        try:
            if math.isfinite(value):
                return
        except OverflowError:
            pass
    raise ValueError(f"{label} must be a finite JSON number")


def _phase_sum(phases):
    return phases.sum(axis=(0, 1)) / math.tau


def _parse_evidence(evidence, mesh, variant):
    if _mesh(evidence.get("mesh"), "prediction mesh") != mesh:
        raise ValueError("prediction mesh differs from requested mesh")
    if _variant(evidence.get("variant"), "prediction variant") != variant:
        raise ValueError("prediction variant differs from requested variant")
    _numbers(evidence.get("phases_rad"), (*mesh, 3), "phases_rad")
    _numbers(evidence.get("raw_chern"), (3,), "raw_chern")
    _numbers(evidence.get("min_direct_gap_t"), (), "min_direct_gap_t")
    _numbers(evidence.get("min_link_overlap"), (3,), "min_link_overlap")

    phases = np.asarray(evidence["phases_rad"], dtype=float)
    raw_chern = np.asarray(evidence["raw_chern"], dtype=float)
    gap = float(evidence["min_direct_gap_t"])
    overlap = np.asarray(evidence["min_link_overlap"], dtype=float)
    if np.any((phases <= -math.pi) | (phases > math.pi)):
        raise ValueError("phases_rad must lie in the principal interval (-pi, pi]")
    if gap <= 0:
        raise ValueError("min_direct_gap_t must be positive")
    if np.any((overlap <= 0) | (overlap > 1 + _ROUND_OFF)):
        raise ValueError("min_link_overlap must be positive and at most one up to roundoff")
    return phases, raw_chern, gap, overlap


def _evaluate_case(case_id, case, evidence, checks, metrics):
    try:
        mesh = _mesh(case.get("mesh"), "requested mesh")
        variant = _variant(case.get("variant"), "requested variant")
        if "gauge_seed" in case and (type(case["gauge_seed"]) is not int or case["gauge_seed"] < 0):
            raise ValueError("gauge_seed must be a nonnegative integer")
        phases, raw_chern, gap, overlap = _parse_evidence(evidence, mesh, variant)
    except ValueError as error:
        checks.append({"name": "case_evidence", "case_id": case_id, "passed": False, "detail": str(error)})
        return
    checks.append({"name": "case_evidence", "case_id": case_id, "passed": True})

    try:
        ref_phases, ref_gap, ref_overlap = _reference(mesh, variant)
    except (ValueError, np.linalg.LinAlgError) as error:
        checks.append({"name": "reference", "case_id": case_id, "passed": False, "detail": str(error)})
        return

    ref_chern = _phase_sum(ref_phases)
    submitted_phase_sum = _phase_sum(phases)
    phase_errors = np.abs(phases - ref_phases)
    worst_index = np.unravel_index(phase_errors.argmax(), phase_errors.shape)
    phase_error_index = [int(index) for index in worst_index]
    metrics[case_id] = {
        "reference_chern": np.rint(ref_chern).astype(int).tolist(),
        "reference_raw_chern": ref_chern.tolist(),
        "reference_min_direct_gap_t": ref_gap,
        "reference_min_link_overlap": ref_overlap.tolist(),
        "reference_max_abs_phase_rad": np.abs(ref_phases).max(axis=(0, 1)).tolist(),
        "reported_raw_chern": raw_chern.tolist(),
        "raw_chern_from_phases": submitted_phase_sum.tolist(),
        "max_abs_phase_error_rad": float(phase_errors[worst_index]),
        "max_phase_error_index": phase_error_index,
        "max_abs_raw_chern_error": float(np.max(np.abs(raw_chern - ref_chern))),
        "abs_direct_gap_error_t": abs(gap - ref_gap),
        "max_abs_link_overlap_error": float(np.max(np.abs(overlap - ref_overlap))),
    }

    comparisons = [
        ("phases_rad", phases[worst_index], ref_phases[worst_index], f" at index {phase_error_index}"),
        ("raw_chern", raw_chern, ref_chern, ""),
        ("raw_chern_from_phases", raw_chern, submitted_phase_sum, " as summed from submitted phases"),
        ("min_direct_gap_t", gap, ref_gap, ""),
        ("min_link_overlap", overlap, ref_overlap, ""),
    ]
    if mesh in _FIGURE_MESHES or variant == "atomic":
        comparisons.append(("expected_chern", ref_chern, _TOPOLOGICAL_COUNTS[variant], " for the reference topology"))
    for name, observed, expected, location in comparisons:
        passed = bool(np.all(np.abs(np.asarray(observed) - expected) <= _ABSOLUTE_TOLERANCE))
        check = {"name": name, "case_id": case_id, "passed": passed}
        if not passed:
            check["detail"] = f"expected {np.asarray(expected).tolist()}{location}, observed {np.asarray(observed).tolist()}"
        checks.append(check)


def _rejected(name, detail):
    return {"status": "rejected", "checks": [{"name": name, "passed": False, "detail": detail}], "metrics": {"cases": {}}}


def evaluate(request):
    """Evaluate one JSON-compatible request, retaining per-case rejection evidence."""
    try:
        requested = _case_map(_object(request, "request").get("cases"), "requested cases")
        predictions = _object(request.get("predictions"), "predictions")
        version = predictions.get("schema_version")
        if type(version) is not int or version != 1:
            raise ValueError("predictions.schema_version must be the integer 1")
        engine = _object(predictions.get("engine"), "predictions.engine")
        for field in ("python", "numpy"):
            value = engine.get(field)
            if not isinstance(value, str) or not value.strip():
                raise ValueError(f"predictions.engine.{field} must be a nonempty string")
        submitted = _case_map(predictions.get("cases"), "prediction cases")
    except ValueError as error:
        return _rejected("request_schema", str(error))

    missing, unexpected = requested.keys() - submitted.keys(), submitted.keys() - requested.keys()
    if missing or unexpected:
        return _rejected("case_ids", f"missing case ids {sorted(missing)!r}, unexpected case ids {sorted(unexpected)!r}")

    checks = [{"name": "request_schema", "passed": True}, {"name": "case_ids", "passed": True}]
    metrics = {}
    for case_id, case in requested.items():
        _evaluate_case(case_id, case, submitted[case_id], checks, metrics)
    status = "qualified" if all(check["passed"] for check in checks) else "rejected"
    return {"status": status, "checks": checks, "metrics": {"cases": metrics}}


def _unique_object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f"duplicate JSON key {key!r}")
        result[key] = value
    return result


def _reject_constant(token):
    raise ValueError(f"{token} is not a JSON number")


def main():
    try:
        request = json.load(sys.stdin.buffer, parse_constant=_reject_constant, object_pairs_hook=_unique_object)
    except (ValueError, RecursionError) as error:
        result = _rejected("json_input", str(error))
    else:
        result = evaluate(request)
    print(json.dumps(result, allow_nan=False))


if __name__ == "__main__":
    main()
