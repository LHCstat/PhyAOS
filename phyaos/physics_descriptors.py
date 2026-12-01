"""Periodic vacancy geometry and local Ni–O descriptors from decorated cells."""

from collections import defaultdict
import math
from numbers import Real
from statistics import fmean


DESCRIPTOR_UNITS: dict[str, str] = {
    "vacancy_pair_distance_min": "angstrom",
    "vacancy_pair_distance_mean": "angstrom",
    "vacancy_pair_inverse_square_mean": "1/angstrom^2",
    "local_ni_o_ni_angle_mean": "radian",
    "local_octahedral_tilt_mean": "radian",
    "local_ni_coordination_mean": "1",
    "local_ni_o_bond_length_distortion_mean": "1",
}

_POSITION_TOLERANCE_ANGSTROM = 1e-8


def comparison_geometry(structure):
    """Group wrapped sites by species for stable periodic comparisons."""
    import numpy as np

    cell, symbols, fractional = _parse_structure(structure)
    positions = np.remainder(fractional, 1.0)
    positions[positions == 1.0] = 0.0
    occupied = defaultdict(list)
    for symbol, position in zip(symbols, positions[:len(symbols)], strict=True):
        occupied[symbol].append(position)
    species = sorted(occupied)
    groups = [occupied[symbol] for symbol in species] + [positions[len(symbols):]]
    signature = (tuple(species), tuple(map(len, groups)))
    return signature, (cell, groups)


def same_cell_geometry(first, second):
    """Compare periodic coordinates modulo translation and unimodular cell basis."""
    import numpy as np
    from scipy.spatial import cKDTree

    first_cell, first_sites = first
    second_cell, second_sites = second
    if not np.array_equal(first_cell, second_cell):
        try:
            basis = np.linalg.solve(second_cell.T, first_cell.T).T
        except np.linalg.LinAlgError:
            return False
        integer_basis = np.rint(basis)
        if (not np.allclose(basis, integer_basis, rtol=0, atol=1e-10)
                or not np.isclose(abs(np.linalg.det(integer_basis)), 1, rtol=0, atol=1e-10)):
            return False
        first_sites = [np.remainder(group @ integer_basis, 1.0) for group in map(np.asarray, first_sites)]

    trees = [cKDTree(right, boxsize=1.0) for right in second_sites]
    anchor = min(range(len(first_sites)), key=lambda index: len(first_sites[index]))

    def matches(shift):
        for left, tree in zip(first_sites, trees, strict=True):
            shifted = np.asarray(left) + shift
            distances, indices = tree.query(shifted, p=np.inf)
            if np.any(distances > 1e-12) or len(set(indices)) != len(left):
                return False
        return True

    if matches(0.0):
        return True
    origin = first_sites[anchor][0]
    return any(matches(np.asarray(position) - origin) for position in second_sites[anchor])


def describe_structure(structure: dict, settings: dict) -> dict[str, float]:
    """Describe a fully periodic cell with at least two distinct oxygen vacancies.

    Cell vectors are rows in Å. Fractional coordinates may use any periodic image.
    Each unordered pair of vacancy sites contributes one minimum-image distance
    to the minimum, mean, and mean inverse-square summaries.

    Local Ni and O sites are those within the vacancy neighborhood radius of any
    vacancy. Each local O with exactly two Ni images inside the bond cutoff gives
    one Ni–O–Ni angle theta and one tilt proxy (pi - theta) / 2. The Ni sites
    contribute coordination counts and the mean squared fractional deviation of
    their bond lengths from their own mean. Bond shells include periodic images.
    A structure must contain a local bridge and at least two bonds per local Ni.
    """
    import numpy as np
    from ase.geometry import find_mic, minkowski_reduce
    from ase.neighborlist import primitive_neighbor_list

    if not isinstance(settings, dict):
        raise ValueError("descriptor settings must be an object")
    bond_cutoff = _positive_cutoff(settings, "ni_o_cutoff_angstrom", 2.5)
    neighborhood = _positive_cutoff(settings, "vacancy_neighborhood_angstrom", 4.5)
    try:
        with np.errstate(over="raise", divide="raise", invalid="raise"):
            cell, symbols, fractional = _parse_structure(structure)
            # Reduce the basis before applying ASE's minimum-image routine so its
            # shortest-vector condition also holds for an unreduced input cell.
            reduced_cell, _ = minkowski_reduce(cell)
            positions = np.remainder(fractional, 1.0) @ cell
            source, target = primitive_neighbor_list(
                "ij", (True, True, True), reduced_cell, positions, _POSITION_TOLERANCE_ANGSTROM,
            )
            if np.any(source != target):
                raise ValueError("sites and vacancies must not have coincident periodic positions")

            site_positions = positions[:len(symbols)]
            vacancies = positions[len(symbols):]
            first, second = np.triu_indices(len(vacancies), k=1)
            _, pair_distances = find_mic(vacancies[second] - vacancies[first], reduced_cell)
            _, site_vacancy_distances = find_mic(
                (site_positions[:, None] - vacancies).reshape(-1, 3), reduced_cell,
            )
            nearby = np.any(
                site_vacancy_distances.reshape(len(symbols), len(vacancies))
                <= neighborhood + _POSITION_TOLERANCE_ANGSTROM,
                axis=1,
            )
            local = _describe_local_geometry(reduced_cell, symbols, site_positions, nearby, bond_cutoff)
            descriptors = {
                "vacancy_pair_distance_min": float(min(pair_distances)),
                "vacancy_pair_distance_mean": fmean(pair_distances),
                "vacancy_pair_inverse_square_mean": fmean(np.square(1.0 / pair_distances)),
                **local,
            }
    except (FloatingPointError, OverflowError, np.linalg.LinAlgError) as exc:
        raise ValueError("cell or positions exceed the range for periodic descriptors") from exc
    if not all(math.isfinite(value) for value in descriptors.values()):
        raise ValueError("cell or positions produced nonfinite periodic descriptors")
    return descriptors


def _positive_cutoff(settings, name, default):
    value = settings.get(name, default)
    try:
        if (
            not isinstance(value, bool) and isinstance(value, Real)
            and math.isfinite(value) and value > 0
        ):
            return float(value)
    except OverflowError:
        pass
    raise ValueError(f"{name} must be a finite positive number")


def _finite_array(value, shape, label):
    import numpy as np

    message = f"{label} must contain finite numbers with shape {shape}"
    try:
        components = np.asarray(value, dtype=object)
        if components.shape != shape or any(
            isinstance(component, bool) or not isinstance(component, Real)
            for component in components.flat
        ):
            raise ValueError(message)
        numbers = components.astype(float)
    except (TypeError, OverflowError) as exc:
        raise ValueError(message) from exc
    if not np.isfinite(numbers).all():
        raise ValueError(message)
    return numbers


def _parse_structure(structure):
    import numpy as np
    from ase.data import atomic_numbers

    if not isinstance(structure, dict):
        raise ValueError("structure must be an object")
    cell = _finite_array(structure.get("cell_angstrom"), (3, 3), "cell_angstrom")
    if np.linalg.matrix_rank(cell) != 3:
        raise ValueError("cell_angstrom must describe a nonsingular three-dimensional cell")

    sites = structure.get("sites")
    if not isinstance(sites, list) or not sites:
        raise ValueError("sites must be a nonempty array of occupied sites")
    symbols = []
    coordinates = []
    for index, site in enumerate(sites):
        if not isinstance(site, dict):
            raise ValueError(f"sites[{index}] must be an object")
        symbol = site.get("element")
        if not isinstance(symbol, str) or not atomic_numbers.get(symbol):
            raise ValueError(f"sites[{index}].element must be a chemical symbol")
        symbols.append(symbol)
        coordinates.append(site.get("fractional"))
    site_coordinates = _finite_array(coordinates, (len(sites), 3), "sites fractional coordinates")

    vacancies = structure.get("vacancies_fractional")
    if not isinstance(vacancies, list) or len(vacancies) < 2:
        raise ValueError("vacancies_fractional must contain at least two oxygen vacancies")
    vacancy_coordinates = _finite_array(vacancies, (len(vacancies), 3), "vacancies_fractional")
    return cell, symbols, np.vstack((site_coordinates, vacancy_coordinates))


def _describe_local_geometry(cell, symbols, positions, nearby, bond_cutoff):
    import numpy as np
    from ase import Atoms
    from ase.neighborlist import neighbor_list

    local_nickel = [index for index, symbol in enumerate(symbols) if symbol == "Ni" and nearby[index]]
    if not local_nickel:
        raise ValueError("vacancy neighborhood contains no local Ni sites")

    atoms = Atoms(symbols, positions=positions, cell=cell, pbc=True)
    source, distances, vectors = neighbor_list(
        "idD", atoms, {("Ni", "O"): bond_cutoff + _POSITION_TOLERANCE_ANGSTROM},
    )
    # ASE groups neighbor rows by their central atom index. Keep all rows for a
    # given center, including separate periodic images of the same other site.
    counts = np.bincount(source, minlength=len(symbols))
    offsets = np.concatenate(([0], np.cumsum(counts)))
    angles = []
    for index, symbol in enumerate(symbols):
        if symbol == "O" and nearby[index] and counts[index] == 2:
            first, second = vectors[offsets[index]:offsets[index + 1]]
            angles.append(math.atan2(np.linalg.norm(np.cross(first, second)), np.dot(first, second)))
    if not angles:
        raise ValueError("vacancy neighborhood contains no O bridging exactly two Ni neighbors")

    distortions = []
    for index in local_nickel:
        if counts[index] < 2:
            raise ValueError("bond length distortion requires at least two O neighbors for each local Ni")
        bonds = distances[offsets[index]:offsets[index + 1]]
        mean_bond = fmean(bonds)
        distortions.append(fmean(np.square((bonds - mean_bond) / mean_bond)))

    return {
        "local_ni_o_ni_angle_mean": fmean(angles),
        "local_octahedral_tilt_mean": fmean((math.pi - angle) / 2 for angle in angles),
        "local_ni_coordination_mean": fmean(counts[local_nickel]),
        "local_ni_o_bond_length_distortion_mean": fmean(distortions),
    }
