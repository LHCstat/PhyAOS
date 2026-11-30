"""Audit group separation and normalized errors on supplied cluster-expansion predictions."""

from decimal import Decimal, DecimalException
from fractions import Fraction
import json
import math
from pathlib import Path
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
    if type(value) not in (int, Decimal):
        raise ValueError(f"{field} must be a finite number.")
    approximate = float(value)
    if not math.isfinite(approximate) or (approximate == 0 and value != 0):
        raise ValueError(f"{field} is outside the supported numeric range.")
    return Fraction(value)


def partition(data, field):
    rows = require(data, field)
    if not isinstance(rows, list):
        raise ValueError(f"{field} must be an array.")
    if not rows:
        raise MissingEvidence(f"{field} must contain at least one structure.")
    identifiers = set()
    groups = set()
    for row in rows:
        if not isinstance(row, dict):
            raise ValueError(f"Each {field} record must be an object.")
        identifier = require(row, "id")
        group = require(row, "group")
        if not label(identifier) or not label(group):
            raise ValueError(f"Each {field} record needs a nonempty id and group.")
        if identifier in identifiers:
            raise ValueError(f"Duplicate {field} structure ID {identifier!r}.")
        identifiers.add(identifier)
        groups.add(group)
    return rows, identifiers, groups


def residual(row, unit):
    reference = real(require(row, "reference_energy"), "reference_energy")
    prediction = real(require(row, "predicted_energy"), "predicted_energy")
    error = prediction - reference
    if unit == "eV/cell":
        count = require(row, "atom_count")
        if type(count) is not int or count <= 0:
            raise ValueError("atom_count must be a positive integer.")
        error /= count
    return error if unit == "meV/atom" else error * 1000


def check(data):
    _, training_ids, training_groups = partition(data, "training")
    holdout, holdout_ids, holdout_groups = partition(data, "holdout")
    ids = sorted(training_ids & holdout_ids)
    groups = sorted(training_groups & holdout_groups)
    if ids or groups:
        return {
            "status": "fail",
            "reason": "Training and holdout overlap in structure IDs or groups.",
            "overlapping_ids": ids,
            "overlapping_groups": groups,
        }

    unit = require(data, "energy_unit")
    if unit not in ("eV/cell", "eV/atom", "meV/atom"):
        raise ValueError("energy_unit must be eV/cell, eV/atom, or meV/atom.")
    if not label(require(data, "energy_reference")):
        raise ValueError("energy_reference must describe the common energy target.")
    thresholds = require(data, "thresholds_mev_per_atom")
    if not isinstance(thresholds, dict) or thresholds.keys() - {"rmse", "max_abs_error"}:
        raise ValueError("thresholds_mev_per_atom must contain rmse or max_abs_error limits.")
    if not thresholds:
        raise MissingEvidence("Provide at least one holdout error limit.")
    limits = {metric: real(limit, metric) for metric, limit in thresholds.items()}
    if any(limit < 0 for limit in limits.values()):
        raise ValueError("Holdout error limits must be nonnegative.")

    errors = [abs(residual(row, unit)) for row in holdout]
    maximum = max(errors)
    mean_square = sum(error ** 2 for error in errors) / len(errors)
    exceeded = []
    if "max_abs_error" in limits and maximum > limits["max_abs_error"]:
        exceeded.append("max_abs_error")
    if "rmse" in limits and mean_square > limits["rmse"] ** 2:
        exceeded.append("rmse")
    # Take the square root after scaling to avoid numeric overflow in the report.
    rmse = float(maximum) * math.sqrt(float(mean_square / maximum ** 2)) if maximum else 0.0
    return {
        "status": "fail" if exceeded else "pass",
        "holdout_count": len(holdout),
        "rmse_mev_per_atom": rmse,
        "max_abs_error_mev_per_atom": float(maximum),
        "exceeded_metrics": exceeded,
    }


def unique_object(items):
    result = {}
    for key, value in items:
        if key in result:
            raise ValueError(f"Duplicate JSON key {key!r}.")
        result[key] = value
    return result


def reject_constant(text):
    raise ValueError(f"Invalid JSON numeric constant {text!r}.")


def main():
    try:
        if len(sys.argv) != 2:
            raise ValueError("Provide exactly one UTF-8 JSON input file.")
        payload = json.loads(
            Path(sys.argv[1]).read_text(encoding="utf-8-sig"),
            object_pairs_hook=unique_object,
            parse_float=Decimal,
            parse_constant=reject_constant,
        )
        if not isinstance(payload, dict):
            raise ValueError("The input must be a JSON object.")
        output = json.dumps(check(payload), allow_nan=False)
    except (MissingEvidence, OSError) as exc:
        output = json.dumps({"status": "unknown", "reason": str(exc)})
    except (ValueError, OverflowError, RecursionError, DecimalException) as exc:
        output = json.dumps({"status": "fail", "reason": str(exc)})
    print(output)


if __name__ == "__main__":
    main()
