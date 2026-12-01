"""Calculate all three FHS band Chern numbers from a JSON request on stdin.

The model and plaquette convention follow Fukui, Hatsugai, and Suzuki,
Eqs. (6)–(9) and Fig. 1 (https://arxiv.org/html/cond-mat/0503172v2).
"""

import json
import platform
import sys

import numpy as np


MIN_DIRECT_GAP_T = 1e-12
MIN_LINK_OVERLAP = 1e-12


def _hamiltonians(nx: int, ny: int, variant: str) -> np.ndarray:
    if variant == "atomic":
        atomic = np.diag([-2.0, 0.0, 2.0]).astype(complex)
        return np.broadcast_to(atomic, (nx, ny, 3, 3))

    kx = np.arange(nx) * (2 * np.pi / (3 * nx))
    ky = np.arange(ny) * (2 * np.pi / ny)
    sites = np.arange(3)
    matrices = np.zeros((nx, ny, 3, 3), dtype=complex)
    matrices[..., sites, sites] = -2 * np.cos(ky[:, None] - 2 * np.pi * (sites + 1) / 3)
    matrices[..., 0, 1] = matrices[..., 1, 0] = -1
    matrices[..., 1, 2] = matrices[..., 2, 1] = -1
    boundary = -np.exp(-3j * kx)
    if variant == "reversed_boundary":
        boundary = boundary.conj()
    matrices[..., 0, 2] = boundary[:, None]
    matrices[..., 2, 0] = boundary.conj()[:, None]
    return matrices


def _calculate_fhs(
    matrices: np.ndarray, gauge_seed: int | None
) -> tuple[np.ndarray, float, np.ndarray]:
    if matrices.ndim != 4 or matrices.shape[-2:] != (3, 3) or 0 in matrices.shape[:2]:
        raise ValueError("Hamiltonians must be a nonempty nx by ny grid of 3 by 3 matrices")
    if not np.isfinite(matrices).all():
        raise ValueError("Hamiltonians contain nonfinite values")

    energies, states = np.linalg.eigh(matrices)
    if not np.isfinite(energies).all():
        raise ValueError("Band energies contain nonfinite values")
    min_gap = float(np.min(np.diff(energies, axis=-1)))
    if min_gap <= MIN_DIRECT_GAP_T:
        raise ValueError("The mesh contains degenerate or nearly degenerate bands")

    if gauge_seed is not None:
        rng = np.random.default_rng(gauge_seed)
        angles = rng.uniform(0, 2 * np.pi, size=energies.shape)
        states = states * np.exp(1j * angles[..., None, :])

    # Eigenvectors are columns. Contract the orbital axis and keep each band's links.
    bra = states.conj()
    overlaps = np.stack([
        np.sum(bra * np.roll(states, -1, axis=axis), axis=-2) for axis in (0, 1)
    ])
    magnitudes = np.abs(overlaps)
    if not np.isfinite(magnitudes).all() or np.any(magnitudes <= MIN_LINK_OVERLAP):
        raise ValueError("The mesh contains a nonfinite or near-zero link overlap")
    min_overlap = magnitudes.min(axis=(0, 1, 2))
    link_x, link_y = overlaps / magnitudes

    # Traverse +x, +y, -x, -y, wrapping both axes with periodic rolls.
    plaquettes = (
        link_x * np.roll(link_y, -1, axis=0)
        * np.roll(link_x, -1, axis=1).conj() * link_y.conj()
    )
    phases = np.angle(plaquettes)
    # Normalizing small overlaps magnifies roundoff. Resolve ties at the cut as +π.
    branch_tolerance = 32 * np.finfo(phases.dtype).eps / min_overlap
    phases[np.abs(np.abs(phases) - np.pi) <= branch_tolerance] = np.pi
    return phases, min_gap, min_overlap


def _simulate_case(case: object) -> dict:
    required = {"id", "mesh", "variant"}
    if not isinstance(case, dict) or not required <= case.keys() <= required | {"gauge_seed"}:
        raise ValueError("Each case must contain id, mesh, and variant, with an optional gauge_seed")
    if not isinstance(case["id"], str):
        raise ValueError("Case id must be a string")
    mesh = case["mesh"]
    if not isinstance(mesh, list) or len(mesh) != 2 or any(type(n) is not int or n <= 0 for n in mesh):
        raise ValueError("Mesh must contain two positive integers")
    variant = case["variant"]
    if variant not in ("paper", "reversed_boundary", "atomic"):
        raise ValueError("Unknown Hamiltonian variant")
    gauge_seed = case.get("gauge_seed")
    if "gauge_seed" in case and (type(gauge_seed) is not int or gauge_seed < 0):
        raise ValueError("Gauge seed must be a nonnegative integer")

    nx, ny = mesh
    phases, min_gap, min_overlap = _calculate_fhs(_hamiltonians(nx, ny, variant), gauge_seed)
    return {
        "id": case["id"],
        "mesh": mesh,
        "variant": variant,
        "phases_rad": phases.tolist(),
        "raw_chern": (phases.sum(axis=(0, 1)) / (2 * np.pi)).tolist(),
        "min_direct_gap_t": min_gap,
        "min_link_overlap": min_overlap.tolist(),
    }


def main() -> int:
    try:
        request = json.load(sys.stdin.buffer)
        if not isinstance(request, dict) or request.keys() != {"cases"} or not isinstance(request["cases"], list):
            raise ValueError("Request must be an object containing a cases list")
        result = {
            "schema_version": 1,
            "engine": {"python": platform.python_version(), "numpy": np.__version__},
            "cases": [_simulate_case(case) for case in request["cases"]],
        }
        print(json.dumps(result, allow_nan=False, separators=(",", ":")))
    except ValueError as error:
        print(f"FHS simulation failed: {error}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
