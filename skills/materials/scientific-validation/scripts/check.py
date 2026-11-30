"""Quantify the stability of one supplied scalar refinement series."""

from decimal import Decimal, DecimalException, localcontext
import json
import math
from pathlib import Path
import sys


METRIC = "max_abs_to_finest"


def number(value, label):
    if type(value) not in (int, Decimal):
        raise ValueError(f"{label} must be a finite number.")
    binary64 = float(value)
    if not math.isfinite(binary64) or (binary64 == 0 and value != 0):
        raise ValueError(f"{label} is outside the supported finite output range.")
    return Decimal(value) if value != 0 else Decimal(0)


def absolute_difference(left, right):
    with localcontext() as context:
        # Preserve decimal input precision when comparing exactly at the tolerance.
        context.prec = max(left.adjusted(), right.adjusted()) - min(
            left.as_tuple().exponent, right.as_tuple().exponent,
        ) + 2
        return abs(left - right)


def check(payload):
    required = ("quantity", "units", "refinement_parameter", "metric", "tolerance", "points")
    missing = [key for key in required if key not in payload]
    if missing:
        return {"status": "unknown", "reason": "Supply every refinement evidence field.", "missing": missing}
    for key in ("quantity", "units", "refinement_parameter"):
        if not isinstance(payload[key], str) or not payload[key].strip():
            raise ValueError(f"{key} must be a nonempty string.")
    if payload["metric"] != METRIC:
        raise ValueError(f"The supported metric is {METRIC}.")

    tolerance = number(payload["tolerance"], "tolerance")
    if tolerance < 0:
        raise ValueError("tolerance must be nonnegative.")
    points = payload["points"]
    if not isinstance(points, list):
        raise ValueError("points must be a list.")
    levels = []
    values = []
    for point in points:
        if not isinstance(point, dict) or "level" not in point or "value" not in point:
            raise ValueError("Each point must supply one level and one value.")
        levels.append(number(point["level"], "point level"))
        values.append(number(point["value"], "observed value"))
    if any(left >= right for left, right in zip(levels, levels[1:])):
        raise ValueError("Levels must be strictly increasing from coarser to finer.")
    if len(points) < 3:
        return {"status": "unknown", "reason": "At least three distinct refinements are required."}

    observed = max(absolute_difference(value, values[-1]) for value in values[-3:-1])
    return {
        "status": "pass" if observed <= tolerance else "fail",
        "quantity": payload["quantity"],
        "units": payload["units"],
        "refinement_parameter": payload["refinement_parameter"],
        "metric": METRIC,
        "finest_level": float(levels[-1]),
        "observed_difference": float(number(observed, "observed difference")),
        "tolerance": float(tolerance),
        "reason": "Compared the two preceding refinement values with the finest supplied value.",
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
    except OSError as exc:
        output = json.dumps({"status": "unknown", "reason": str(exc)})
    except (ValueError, OverflowError, RecursionError, DecimalException) as exc:
        output = json.dumps({"status": "fail", "reason": str(exc)})
    print(output)


if __name__ == "__main__":
    main()
