"""Validate supplied symmetry operations of a decorated periodic cell."""

from pathlib import Path
import json
import math
import sys


class MissingEvidence(Exception):
    pass


def require(data, field):
    if field not in data:
        raise MissingEvidence(f"Missing {field}.")
    return data[field]


def label(value):
    return isinstance(value, str) and bool(value.strip())


def real(value, field):
    if type(value) not in (int, float) or not math.isfinite(value):
        raise ValueError(f"{field} must be a finite number.")
    return float(value)


def vector(value, field):
    if not isinstance(value, list) or len(value) != 3:
        raise ValueError(f"{field} must have three components.")
    return tuple(real(component, field) for component in value)


def matrix(value, field):
    if not isinstance(value, list) or len(value) != 3:
        raise ValueError(f"{field} must have three rows.")
    return tuple(vector(row, field) for row in value)


def determinant(rows):
    a, b, c = rows
    return (
        a[0] * (b[1] * c[2] - b[2] * c[1])
        - a[1] * (b[0] * c[2] - b[2] * c[0])
        + a[2] * (b[0] * c[1] - b[1] * c[0])
    )


def dot(left, right):
    return math.fsum(a * b for a, b in zip(left, right, strict=True))


def lattice_basis(data):
    basis = matrix(require(data, "lattice_angstrom"), "lattice_angstrom")
    scale = max(abs(component) for row in basis for component in row)
    if not scale:
        raise ValueError("lattice_angstrom must define a nonzero cell.")
    basis = tuple(tuple(component / scale for component in row) for row in basis)
    lengths = [math.hypot(*row) for row in basis]
    if not all(lengths):
        raise ValueError("lattice_angstrom must contain three nonzero basis vectors.")
    unit_rows = [tuple(component / length for component in row) for row, length in zip(basis, lengths)]
    if abs(determinant(unit_rows)) <= 1e-12:
        raise ValueError("lattice_angstrom must define a numerically nondegenerate 3D cell.")
    return basis, lengths


def rotation_matrix(value):
    if not isinstance(value, list) or len(value) != 3 or any(
        not isinstance(row, list) or len(row) != 3 or any(type(x) is not int for x in row)
        for row in value
    ):
        raise ValueError("rotation must be a three-by-three integer matrix.")
    if abs(determinant(value)) != 1:
        raise ValueError("rotation must have determinant +1 or -1.")
    return value


def preserves_metric(rotation, basis, lengths, tolerance):
    # The columns of R give the images of the fractional basis vectors.
    images = [
        tuple(dot(coefficients, components) for components in zip(*basis))
        for coefficients in zip(*rotation)
    ]
    for i in range(3):
        for j in range(i, 3):
            scale = lengths[i] * lengths[j]
            if not scale:
                raise MissingEvidence("The lattice metric is outside the numerical range.")
            if abs(dot(images[i], images[j]) - dot(basis[i], basis[j])) > tolerance * scale:
                return False
    return True


def permutation_for(rotation, translation, sites, tolerance):
    permutation = []
    for index, (species, position) in enumerate(sites):
        target = tuple((dot(row, position) + shift) % 1 for row, shift in zip(rotation, translation))
        matches = [
            candidate for candidate, (other_species, other_position) in enumerate(sites)
            if species == other_species and all(
                abs(math.remainder(left - right, 1.0)) <= tolerance
                for left, right in zip(target, other_position)
            )
        ]
        if not matches:
            raise ValueError(f"Site {index} has no periodic image with species {species}.")
        if len(matches) > 1:
            raise MissingEvidence(f"Site {index} has multiple periodic images within tolerance.")
        permutation.append(matches[0])
    if len(set(permutation)) != len(sites):
        raise ValueError("The periodic site mapping is not one-to-one.")
    return permutation


def check(data):
    basis, lengths = lattice_basis(data)
    tolerance = real(data.get("fractional_tolerance", 1e-6), "fractional_tolerance")
    metric_tolerance = real(data.get("metric_relative_tolerance", 1e-8), "metric_relative_tolerance")
    if not 0 < tolerance < 0.5 or not 0 < metric_tolerance < 1:
        raise ValueError("Specify a fractional tolerance in (0, 0.5) and metric tolerance in (0, 1).")

    records = require(data, "sites")
    operations = require(data, "operations")
    if not isinstance(records, list) or not isinstance(operations, list):
        raise ValueError("sites and operations must be arrays.")
    if not records or not operations:
        raise MissingEvidence("Provide at least one site and one candidate operation.")
    sites = []
    for record in records:
        if not isinstance(record, dict):
            raise ValueError("Each site must be an object.")
        species = require(record, "species")
        if not label(species):
            raise ValueError("Each site must have a nonempty species label.")
        position = tuple(x % 1 for x in vector(require(record, "fractional"), "fractional"))
        sites.append((species, position))

    permutations = []
    for index, operation in enumerate(operations):
        if not isinstance(operation, dict):
            raise ValueError(f"Operation {index} must be an object.")
        rotation = rotation_matrix(require(operation, "rotation"))
        translation = tuple(x % 1 for x in vector(require(operation, "translation"), "translation"))
        if not preserves_metric(rotation, basis, lengths, metric_tolerance):
            return {"status": "fail", "operation_index": index, "reason": "Rotation changes the lattice metric."}
        try:
            permutations.append(permutation_for(rotation, translation, sites, tolerance))
        except MissingEvidence as exc:
            return {"status": "unknown", "operation_index": index, "reason": str(exc)}
        except ValueError as exc:
            return {"status": "fail", "operation_index": index, "reason": str(exc)}
    return {"status": "pass", "site_permutations": permutations}


def unique_object(items):
    result = {}
    for key, value in items:
        if key in result:
            raise ValueError(f"Duplicate JSON key {key!r}.")
        result[key] = value
    return result


def finite_json_float(text):
    value = float(text)
    if not math.isfinite(value):
        raise ValueError("JSON numbers must be finite.")
    return value


def main():
    try:
        if len(sys.argv) != 2:
            raise ValueError("Provide exactly one UTF-8 JSON input file.")
        payload = json.loads(
            Path(sys.argv[1]).read_text(encoding="utf-8-sig"),
            object_pairs_hook=unique_object,
            parse_float=finite_json_float,
            parse_constant=finite_json_float,
        )
        if not isinstance(payload, dict):
            raise ValueError("The input must be a JSON object.")
        output = json.dumps(check(payload), allow_nan=False)
    except (MissingEvidence, OSError) as exc:
        output = json.dumps({"status": "unknown", "reason": str(exc)})
    except (ValueError, OverflowError, RecursionError) as exc:
        output = json.dumps({"status": "fail", "reason": str(exc)})
    print(output)


if __name__ == "__main__":
    main()
