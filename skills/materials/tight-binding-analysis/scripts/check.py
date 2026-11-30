"""Parse a Wannier90 real-space Hamiltonian and test elementwise Hermiticity."""

import json
import math
from pathlib import Path
import sys


def parse_hr(hr_text):
    lines = hr_text.splitlines()
    if len(lines) < 4:
        raise ValueError("The file must include the comment, dimensions and degeneracy block.")
    num_wann = int(lines[1])
    nrpts = int(lines[2])
    if num_wann <= 0 or nrpts <= 0:
        raise ValueError("num_wann and nrpts must be positive integers.")

    degeneracies = []
    next_line = 3
    while len(degeneracies) < nrpts and next_line < len(lines):
        values = lines[next_line].split()
        if not values or len(values) > nrpts - len(degeneracies):
            raise ValueError("The degeneracy block must contain exactly nrpts integers.")
        degeneracies.extend(int(value) for value in values)
        next_line += 1
    if len(degeneracies) != nrpts or any(weight <= 0 for weight in degeneracies):
        raise ValueError("The file must provide nrpts positive degeneracies.")

    records = [line.split() for line in lines[next_line:] if line.strip()]
    block_size = num_wann * num_wann
    if len(records) != nrpts * block_size:
        raise ValueError("Expected nrpts × num_wann² Hamiltonian records.")

    blocks = {}
    weights = {}
    for index, weight in enumerate(degeneracies):
        start = index * block_size
        matrix = {}
        vector = None
        for fields in records[start:start + block_size]:
            if len(fields) != 7:
                raise ValueError("Each Hamiltonian record must have seven fields.")
            rx, ry, rz, m, n = map(int, fields[:5])
            row_vector = (rx, ry, rz)
            if vector is None:
                vector = row_vector
            if vector != row_vector or vector in blocks:
                raise ValueError("Each lattice vector must have one complete contiguous block.")
            if not (1 <= m <= num_wann and 1 <= n <= num_wann) or (m, n) in matrix:
                raise ValueError("The block has an invalid or duplicate matrix index.")
            real, imag = (finite_json_float(value.replace("D", "e").replace("d", "e")) for value in fields[5:])
            matrix[m, n] = complex(real, imag)
        blocks[vector] = matrix
        weights[vector] = weight
    return num_wann, nrpts, blocks, weights


def check(payload):
    if "hr_text" not in payload:
        return {"status": "unknown", "reason": "Supply the complete copied hr.dat text."}
    hr_text = payload["hr_text"]
    if not isinstance(hr_text, str):
        raise ValueError("hr_text must be a string.")
    if not hr_text.strip():
        return {"status": "unknown", "reason": "The supplied Hamiltonian text is empty."}

    tolerance = payload.get("tolerance_ev", 1e-6)
    if type(tolerance) not in (int, float) or not math.isfinite(tolerance) or tolerance < 0:
        raise ValueError("tolerance_ev must be a finite nonnegative number.")
    num_wann, nrpts, blocks, weights = parse_hr(hr_text)
    result = {"num_wann": num_wann, "nrpts": nrpts, "tolerance_ev": tolerance}

    missing = []
    mismatched_weights = []
    maximum = 0.0
    for vector, matrix in blocks.items():
        opposite = tuple(-component for component in vector)
        if opposite not in blocks:
            missing.append(vector)
            continue
        if vector > opposite:
            continue
        if weights[vector] != weights[opposite]:
            mismatched_weights.append(vector)
        partner = blocks[opposite]
        for (m, n), value in matrix.items():
            maximum = max(maximum, abs(value - partner[n, m].conjugate()))

    if missing:
        return {"status": "fail", **result, "missing_pairs": sorted(missing), "reason": "A lattice vector lacks its opposite block."}
    if mismatched_weights:
        return {"status": "fail", **result, "reason": "Opposite Wigner-Seitz vectors have unequal degeneracies."}
    if not math.isfinite(maximum):
        return {"status": "fail", **result, "reason": "The Hermiticity residual exceeds the finite output range."}
    if maximum > tolerance:
        return {
            "status": "fail", **result, "max_residual_ev": maximum,
            "reason": "The maximum H(R) versus H(-R) conjugate-transpose residual exceeds tolerance.",
        }
    return {"status": "pass", **result, "max_residual_ev": maximum}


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
