"""Review normalized POSCAR, POTCAR, and INCAR DFT+U inputs."""

import argparse
import json
from math import isfinite
from pathlib import Path


def finite_number(value):
    try:
        return type(value) in (int, float) and isfinite(value)
    except OverflowError:
        return False


def nonempty_label(value):
    return isinstance(value, str) and bool(value.strip()) and value.strip() == value


def orbital_index(value):
    return type(value) is int and value >= -1


def check(request):
    errors = []
    missing = []
    result = {"ldau_type": None, "species_parameters": []}

    groups = []
    for name in ("poscar_species", "potcar_species"):
        values = request.get(name)
        if values is None:
            missing.append(f"Supply {name} in source order.")
        elif not isinstance(values, list) or not values or not all(map(nonempty_label, values)):
            errors.append(f"{name} must be a nonempty array of species labels.")
        else:
            groups.append(values)

    if len(groups) == 2 and groups[0] != groups[1]:
        errors.append("POSCAR and POTCAR species groups differ in count or order.")

    incar = request.get("incar")
    target = request.get("target_ldau_l")
    if target is not None and (
        not isinstance(target, list) or not target or not all(map(orbital_index, target))
    ):
        errors.append("target_ldau_l must be a nonempty array of orbital indices >= -1.")
        target = None
    count = len(groups[0]) if groups else None
    if target is not None and count is not None and len(target) != count:
        errors.append("target_ldau_l requires one entry per species group.")

    if incar is None:
        missing.append("Supply normalized INCAR tags.")
    elif not isinstance(incar, dict):
        errors.append("incar must be an object.")
    else:
        ldau = incar.get("LDAU")
        if ldau is None:
            missing.append("Supply the effective LDAU flag.")
        elif type(ldau) is not bool:
            errors.append("LDAU must be a boolean.")
        elif ldau:
            check_hubbard(incar, count, target, errors, missing, result)
        elif target is not None and any(index >= 0 for index in target):
            errors.append("LDAU is disabled but the requested protocol specifies correlated groups.")

    if not errors and not missing and result["ldau_type"] is not None:
        result["species_parameters"] = interpret(groups[0], incar, result["ldau_type"])
        if result["species_parameters"] is None:
            result["species_parameters"] = []
            errors.append("The Dudarev difference is outside the finite numeric range.")

    status = "fail" if errors else "unknown" if missing else "pass"
    return {"status": status, "issues": errors + missing, **result}


def check_hubbard(incar, count, target, errors, missing, result):
    variant = incar.get("LDAUTYPE", 2)
    if type(variant) is not int or variant not in (1, 2, 3, 4):
        errors.append("LDAUTYPE must be 1, 2, 3 or 4.")
    else:
        result["ldau_type"] = variant

    lengths = set()
    if count is not None:
        lengths.add(count)
    for tag, valid in (("LDAUL", orbital_index), ("LDAUU", finite_number), ("LDAUJ", finite_number)):
        values = incar.get(tag)
        if values is None:
            missing.append(f"Supply all effective {tag} entries in species-group order.")
        elif not isinstance(values, list) or not values or not all(map(valid, values)):
            errors.append(f"{tag} must be a nonempty array of valid entries.")
        else:
            lengths.add(len(values))

    if len(lengths) > 1:
        errors.append("LDAUL, LDAUU and LDAUJ each require one entry per species group.")
    if target is not None and isinstance(incar.get("LDAUL"), list) and incar["LDAUL"] != target:
        errors.append("LDAUL differs from the intended ordered orbital indices.")


def interpret(species, incar, variant):
    parameters = []
    for label, orbital_index, u, j in zip(species, incar["LDAUL"], incar["LDAUU"], incar["LDAUJ"]):
        row = {"species": label, "l": orbital_index}
        if orbital_index >= 0:
            if variant == 2:
                effective = float(u) - float(j)
                if not isfinite(effective):
                    return None
                row["u_eff_ev"] = effective
            elif variant == 3:
                row.update(spin_up_potential_ev=u, spin_down_potential_ev=j)
            else:
                row.update(u_ev=u, j_ev=j)
        parameters.append(row)
    return parameters


def reject_constant(value):
    raise ValueError(f"{value} is not a JSON number")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("request", type=Path)
    args = parser.parse_args()
    try:
        with args.request.open(encoding="utf-8-sig") as stream:
            request = json.load(stream, parse_constant=reject_constant)
    except (OSError, ValueError) as error:
        parser.error(str(error))
    if not isinstance(request, dict):
        parser.error("request must be a JSON object")
    print(json.dumps(check(request), allow_nan=False))


if __name__ == "__main__":
    main()
