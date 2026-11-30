"""Assess VASP electronic and ionic stopping criteria from normalized evidence."""

import argparse
import json
from math import isfinite
from pathlib import Path


def finite_number(value):
    try:
        return type(value) in (int, float) and isfinite(value)
    except OverflowError:
        return False


def positive_integer(value):
    return type(value) is int and value > 0


def comparison(status, criterion, **details):
    return {"status": status, "criterion": criterion, **details}


def check(request):
    incar = request.get("incar", {})
    electronic_steps = request.get("electronic_steps", [])
    ionic = request.get("ionic", {})
    run_complete = request.get("run_complete")
    if not isinstance(incar, dict) or not isinstance(ionic, dict):
        return {"status": "fail", "issue": "incar and ionic must be objects."}
    if not isinstance(electronic_steps, list) or not all(
        isinstance(step, dict) for step in electronic_steps
    ):
        return {"status": "fail", "issue": "electronic_steps must be an array of objects."}
    if run_complete is not None and type(run_complete) is not bool:
        return {"status": "fail", "issue": "run_complete must be a boolean."}

    ibrion = incar.get("IBRION")
    nsw = incar.get("NSW")
    steps_done = ionic.get("steps_done")
    ediff = incar.get("EDIFF")
    ediffg = incar.get("EDIFFG")
    if ibrion is not None and type(ibrion) is not int:
        return {"status": "fail", "issue": "IBRION must be an integer."}
    if nsw is not None and (type(nsw) is not int or nsw < -1):
        return {"status": "fail", "issue": "NSW must be an integer >= -1."}
    if steps_done is not None and (type(steps_done) is not int or steps_done < 0):
        return {"status": "fail", "issue": "ionic.steps_done must be a nonnegative integer."}
    if ediff is not None and (not finite_number(ediff) or ediff < 0):
        return {"status": "fail", "issue": "EDIFF must be a finite nonnegative number."}
    if ediffg is not None and not finite_number(ediffg):
        return {"status": "fail", "issue": "EDIFFG must be a finite number."}

    mode = run_mode(ibrion, nsw)
    expected_steps = max(nsw or 0, 1) if mode == "static" else steps_done
    electronic = check_electronic(electronic_steps, ediff, expected_steps)
    ionic_result = check_ionic(mode, ionic, nsw, ediffg, run_complete)
    trajectory = check_trajectory(mode, steps_done, nsw, run_complete)

    component_statuses = {stage["status"] for stage in (electronic, ionic_result, trajectory)}
    if "fail" in component_statuses:
        status = "fail"
    elif "unknown" in component_statuses or run_complete is not True:
        status = "unknown"
    else:
        status = "pass"
    return {
        "status": status, "mode": mode, "electronic": electronic,
        "ionic": ionic_result, "trajectory": trajectory,
    }


def run_mode(ibrion, nsw):
    if ibrion == 0:
        return "md"
    if ibrion == -1:
        return "static"
    if ibrion in (1, 2, 3):
        return "static" if nsw in (-1, 0) else "relaxation"
    if ibrion is not None:
        return "unsupported"
    return "static" if nsw in (-1, 0) else "unknown"


def check_electronic(steps, threshold, expected):
    if threshold is None:
        return comparison("unknown", "EDIFF")
    if threshold == 0:
        return comparison("unknown", "fixed_steps")

    checked_steps = set()
    failed_steps = []
    seen = set()
    for entry in steps:
        index = entry.get("step")
        if not positive_integer(index) or index in seen or (expected is not None and index > expected):
            return comparison("fail", "EDIFF", issue="Invalid, duplicate, or out-of-range step index.")
        seen.add(index)
        if entry.get("complete") is not True:
            continue
        changes = [entry.get("energy_change_ev"), entry.get("band_energy_change_ev")]
        if any(finite_number(value) and abs(value) >= threshold for value in changes):
            failed_steps.append(index)
        if all(map(finite_number, changes)):
            checked_steps.add(index)

    if failed_steps:
        return comparison("fail", "EDIFF", threshold_ev=threshold, failed_steps=sorted(failed_steps))
    status = "pass" if expected and len(checked_steps) == expected else "unknown"
    return comparison(status, "EDIFF", threshold_ev=threshold, steps_checked=len(checked_steps))


def check_ionic(mode, evidence, nsw, threshold, run_complete):
    if mode in ("static", "md"):
        return comparison("not_applicable", "none")
    if mode != "relaxation":
        return comparison("unknown", "EDIFFG")
    steps_done = evidence.get("steps_done")
    if steps_done is not None and nsw is not None and steps_done > nsw:
        return comparison("fail", "NSW", issue="Completed ionic steps exceed NSW.")
    if threshold is None:
        return comparison("unknown", "EDIFFG")
    if threshold == 0:
        return comparison("unknown", "fixed_steps", target_steps=nsw)

    if threshold < 0:
        minimum_steps = 1
        criterion = "maximum_force"
        quantity = evidence.get("max_force_ev_per_angstrom")
        if finite_number(quantity) and quantity < 0:
            return comparison("fail", criterion, issue="A force norm cannot be negative.")
    else:
        minimum_steps = 2
        criterion = "ionic_energy_change"
        quantity = evidence.get("energy_change_ev")

    if run_complete is not True or nsw is None or steps_done is None or steps_done < minimum_steps:
        return comparison("unknown", criterion)
    if not finite_number(quantity):
        return comparison("unknown", criterion)
    status = "pass" if abs(quantity) < abs(threshold) else "fail"
    return comparison(status, criterion, threshold=abs(threshold), observed=abs(quantity))


def check_trajectory(mode, steps_done, nsw, run_complete):
    if mode != "md":
        return comparison("not_applicable", "none")
    if steps_done is None or not positive_integer(nsw):
        return comparison("unknown", "NSW")
    if run_complete is not True and steps_done <= nsw:
        return comparison("unknown", "NSW")
    status = "pass" if steps_done == nsw else "fail"
    return comparison(status, "NSW", target_steps=nsw, observed_steps=steps_done)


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
