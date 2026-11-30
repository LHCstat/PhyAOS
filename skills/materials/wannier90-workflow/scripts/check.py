"""Check retained band counts and energy-window rank at each supplied k-point."""

import json
import math
from pathlib import Path
import sys


def positive_integer(value):
    return type(value) is int and value > 0


def finite_number(value):
    return type(value) in (int, float) and math.isfinite(value)


def read_window(payload, key):
    if key not in payload:
        return None
    bounds = payload[key]
    if not isinstance(bounds, list) or len(bounds) != 2 or not all(map(finite_number, bounds)):
        raise ValueError(f"{key} must contain two finite numbers in eV.")
    if bounds[0] > bounds[1]:
        raise ValueError(f"{key} lower bound exceeds its upper bound.")
    return bounds


def in_window(energy, bounds):
    return bounds is None or bounds[0] <= energy <= bounds[1]


def check(payload):
    for key in ("num_wann", "num_bands", "original_num_bands"):
        if key in payload and not positive_integer(payload[key]):
            raise ValueError(f"{key} must be a positive integer.")
    excluded = payload.get("exclude_bands", [])
    if not isinstance(excluded, list) or not all(map(positive_integer, excluded)):
        raise ValueError("exclude_bands must list positive one-based original band indices.")
    if len(excluded) != len(set(excluded)):
        raise ValueError("exclude_bands contains duplicate indices.")

    num_wann = payload.get("num_wann")
    retained = payload.get("num_bands")
    original = payload.get("original_num_bands")
    if original is not None:
        if any(band > original for band in excluded):
            raise ValueError("exclude_bands contains an index outside the original bands.")
        if retained is not None and retained != original - len(excluded):
            raise ValueError("num_bands differs from original_num_bands minus the excluded count.")
    if num_wann is None or retained is None:
        return {"status": "unknown", "reason": "Supply num_wann and the retained num_bands."}

    result = {"retained_bands": retained, "checked_kpoints": 0}
    if num_wann > retained:
        return {"status": "fail", **result, "reason": "Too few retained bands for the target rank."}

    rows = payload.get("eigenvalues_ev", [])
    if not isinstance(rows, list):
        raise ValueError("eigenvalues_ev must be a list of retained eigenvalue rows.")
    for index, row in enumerate(rows, 1):
        if not isinstance(row, list) or len(row) != retained or not all(map(finite_number, row)):
            raise ValueError(f"k-point {index} must have exactly {retained} finite retained eigenvalues.")

    if num_wann == retained:
        return {"status": "pass", **result, "reason": "The isolated manifold has the target rank."}

    projectability = payload.get("dis_froz_proj", False)
    spheres = payload.get("dis_spheres_num", 0)
    if type(projectability) is not bool or type(spheres) is not int or spheres < 0:
        raise ValueError("dis_froz_proj must be Boolean and dis_spheres_num a nonnegative integer.")
    if projectability or spheres:
        return {"status": "unknown", **result, "reason": "Use this check for full-mesh energy disentanglement."}

    outer = read_window(payload, "outer_window_ev")
    frozen = read_window(payload, "frozen_window_ev")
    if frozen is not None and outer is not None and (frozen[0] < outer[0] or frozen[1] > outer[1]):
        raise ValueError("The frozen energy window must lie inside the outer energy window.")
    if not rows and (outer is not None or frozen is not None):
        return {"status": "unknown", **result, "reason": "Supply retained eigenvalues at each k-point."}

    violations = []
    for index, row in enumerate(rows, 1):
        if any(left > right for left, right in zip(row, row[1:])):
            raise ValueError(f"k-point {index} must retain nondecreasing eigenvalues in band order.")
        outer_count = sum(in_window(energy, outer) for energy in row)
        frozen_count = 0 if frozen is None else sum(in_window(energy, frozen) for energy in row)
        if not frozen_count <= num_wann <= outer_count:
            violations.append({"kpoint": index, "outer_count": outer_count, "frozen_count": frozen_count})
    result["checked_kpoints"] = len(rows)
    if violations:
        return {
            "status": "fail", **result, "violations": violations,
            "reason": "At every k-point the frozen count must be at most the target rank and the outer count at least the target rank.",
        }
    return {"status": "pass", **result, "reason": "The supplied band counts meet the rank constraints."}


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
    except OSError as exc:
        output = json.dumps({"status": "unknown", "reason": str(exc)})
    except (ValueError, OverflowError, RecursionError) as exc:
        output = json.dumps({"status": "fail", "reason": str(exc)})
    print(output)


if __name__ == "__main__":
    main()
