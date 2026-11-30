"""Interpret copied Slurm accounting rows for one job and its displayed steps."""

import json
import math
from pathlib import Path
import re
import sys


FAILURE_STATES = {
    "BOOT_FAIL", "CANCELLED", "DEADLINE", "FAILED", "LAUNCH_FAILED",
    "NODE_FAIL", "OUT_OF_MEMORY", "PREEMPTED", "TIMEOUT",
}
EXIT_CODE = re.compile(r"[0-9]+:[0-9]+")
CANCELLATION = re.compile(r"CANCELLED BY [0-9]+")


def read_state(record):
    state = record.get("State")
    if not isinstance(state, str):
        return None
    state = state.strip().upper().removesuffix("+").rstrip()
    if CANCELLATION.fullmatch(state):
        return "CANCELLED"
    return state or None


def read_exit_code(value):
    if isinstance(value, str) and EXIT_CODE.fullmatch(value.strip()):
        return any(digit not in "0:" for digit in value.strip())
    return None


def check(payload):
    if "job_id" not in payload or "records" not in payload:
        return {"status": "unknown", "reason": "Supply a job_id and copied accounting records."}
    job_id = payload["job_id"]
    records = payload["records"]
    if not isinstance(job_id, str) or not job_id or "." in job_id or job_id.endswith("+") or any(c.isspace() for c in job_id):
        raise ValueError("job_id must be a complete allocation JobID, without a step suffix.")
    if not isinstance(records, list):
        raise ValueError("records must be a list of copied accounting rows.")

    matching = {}
    truncated_ids = []
    for record in records:
        if not isinstance(record, dict):
            raise ValueError("Each accounting row must be a JSON object.")
        record_id = record.get("JobID")
        if not isinstance(record_id, str) or not record_id.strip():
            raise ValueError("Each accounting row must supply its JobID string.")
        record_id = record_id.strip()
        if record_id.endswith("+"):
            prefix = record_id[:-1]
            if job_id.startswith(prefix) or prefix.startswith(job_id + "."):
                truncated_ids.append(record_id)
            continue
        if record_id != job_id and not record_id.startswith(job_id + "."):
            continue
        if record_id in matching:
            return {"status": "unknown", "reason": "Repeated JobIDs require records from one cluster and one attempt."}
        matching[record_id] = record

    job_state = read_state(matching.get(job_id, {}))
    result = {"job_id": job_id, "job_state": job_state}
    failed = []
    unresolved = []
    for record_id, record in matching.items():
        state = read_state(record)
        exit_failed = read_exit_code(record.get("ExitCode"))
        derived = record.get("DerivedExitCode")
        derived_failed = read_exit_code(derived)
        if state in FAILURE_STATES or exit_failed or derived_failed:
            failed.append(record_id)
        elif state != "COMPLETED" or exit_failed is None or (
            derived not in (None, "") and derived_failed is None
        ):
            unresolved.append(record_id)

    if failed:
        return {
            "status": "fail", **result, "failed_records": failed,
            "reason": "A copied job or step record shows an unsuccessful state or a nonzero exit code or signal.",
        }
    if truncated_ids:
        return {
            "status": "unknown", **result, "truncated_ids": truncated_ids,
            "reason": "Copy the full JobID for each clipped row that may belong to this allocation.",
        }
    if job_id not in matching:
        return {"status": "unknown", **result, "reason": "The allocation record is missing."}
    if unresolved:
        return {
            "status": "unknown", **result, "unresolved_records": unresolved,
            "reason": "Some copied records lack conclusive completion and exit-code evidence.",
        }
    return {
        "status": "pass", **result,
        "reason": "The copied allocation and any supplied steps report scheduler completion.",
    }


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
