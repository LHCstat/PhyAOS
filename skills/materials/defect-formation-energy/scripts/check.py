"""Audit formation-energy bookkeeping for a supplied point defect."""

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


def charged_contributions(terms, charge):
    if not isinstance(terms, dict):
        raise ValueError("charge_terms must be an object.")
    for field in ("vbm_reference", "correction_reference", "alignment_reference"):
        if not label(require(terms, field)):
            raise ValueError(f"{field} must identify the relevant reference.")
    fermi = real(require(terms, "fermi_from_vbm_ev"), "fermi_from_vbm_ev")
    vbm = real(require(terms, "vbm_ev"), "vbm_ev")
    correction = real(require(terms, "correction_ev"), "correction_ev")
    included = require(terms, "alignment_included")
    if type(included) is not bool:
        raise ValueError("alignment_included must be Boolean.")
    if included and "alignment_ev" in terms:
        raise ValueError("alignment_ev would duplicate alignment in correction_ev.")
    alignment = 0 if included else charge * real(
        require(terms, "alignment_ev"), "alignment_ev"
    )
    return charge * (vbm + fermi), alignment, correction


def check(data):
    if require(data, "atom_change_convention") != "added-positive":
        raise ValueError("Atom changes must use positive additions and negative removals.")
    bulk = real(require(data, "bulk_energy_ev"), "bulk_energy_ev")
    defect = real(require(data, "defect_energy_ev"), "defect_energy_ev")
    charge = require(data, "charge")
    if type(charge) is not int:
        raise ValueError("charge must be an integer in units of the elementary charge.")
    changes = require(data, "atom_changes")
    potentials = require(data, "chemical_potentials_ev")
    if not isinstance(changes, dict) or not isinstance(potentials, dict):
        raise ValueError("atom_changes and chemical_potentials_ev must be objects.")
    if any(not label(species) or type(count) is not int for species, count in changes.items()):
        raise ValueError("atom_changes must map species names to signed integer counts.")
    chemical_potentials = {
        species: real(value, f"chemical potential for {species}")
        for species, value in potentials.items()
    }
    missing = sorted(changes.keys() - chemical_potentials.keys() - {
        species for species, count in changes.items() if count == 0
    })
    if missing:
        raise MissingEvidence(f"Missing chemical potentials for {', '.join(missing)}.")
    reservoir = sum(
        -count * chemical_potentials[species] for species, count in changes.items() if count
    )
    electron = alignment = correction = 0
    if charge:
        electron, alignment, correction = charged_contributions(require(data, "charge_terms"), charge)
    elif "charge_terms" in data:
        raise ValueError("charge_terms are only defined for nonzero charge.")

    cell_difference = defect - bulk
    formation = cell_difference + reservoir + electron + alignment + correction
    result = {
        "status": "pass",
        "formation_energy_ev": float(formation),
        "cell_difference_ev": float(cell_difference),
        "reservoir_term_ev": float(reservoir),
        "electron_term_ev": float(electron),
        "alignment_term_ev": float(alignment),
        "correction_term_ev": float(correction),
    }
    if "reported_formation_energy_ev" in data:
        reported = real(data["reported_formation_energy_ev"], "reported_formation_energy_ev")
        tolerance = real(require(data, "tolerance_ev"), "tolerance_ev")
        if tolerance < 0:
            raise ValueError("tolerance_ev must be nonnegative.")
        difference = formation - reported
        result["reported_difference_ev"] = float(difference)
        if abs(difference) > tolerance:
            result.update(status="fail", reason="Reported formation energy differs beyond tolerance_ev.")
    return result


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
