"""Match VASP diagnostics against supplied, attributed log text."""

import argparse
import json
from pathlib import Path
import re


SIGNATURES = (
    (r"ZBRENT:\s+fatal (?:error|internal) in bracke?ting\b", "ionic_line_search", "fatal"),
    (r"Error reading item\s+['\"]?[A-Z][A-Z0-9_]*['\"]?\s+from file INCAR\b", "incar_read", "fatal"),
    (r"BRMIX:\s+very serious problems\b", "charge_mixing", "warning"),
    (r"LAPACK:\s+Routine ZPOTRF failed\b", "overlap_factorization", "warning"),
    (r"General timing and accounting informations for this job:\s*$", "timing_footer", "completion"),
)
PATTERNS = [
    (re.compile(r"^\s*(?:\|\s*)?" + pattern, re.IGNORECASE), category, severity)
    for pattern, category, severity in SIGNATURES
]
NEXT_CHECKS = {
    "ionic_line_search": "Inspect the preceding electronic steps, energies and forces, and compare the VASP version with the documented bracketing fix.",
    "incar_read": "Inspect the reported INCAR tag, its value and nearby formatting against the tag documentation.",
    "charge_mixing": "Inspect the subsequent SCF history and effective occupation, spin and restart settings.",
    "overlap_factorization": "Inspect earlier electronic and geometry output and whether any starting wavefunctions match the inputs.",
}


def check(request):
    logs = request.get("logs", [])
    if not isinstance(logs, list):
        return {"status": "fail", "issue": "logs must be an array.", "evidence": []}

    evidence = []
    complete_footer = False
    invalid_log = False
    for log in logs:
        if not isinstance(log, dict):
            invalid_log = True
            continue

        source = log.get("source")
        body = log.get("text")
        start = log.get("start_line", 1)
        complete = log.get("complete", False)
        if (
            not isinstance(source, str) or not source.strip() or not isinstance(body, str)
            or type(start) is not int or start < 1 or type(complete) is not bool
        ):
            invalid_log = True
            continue

        for index, line in enumerate(re.split(r"\r\n|\r|\n", body), start):
            for pattern, category, severity in PATTERNS:
                if pattern.search(line):
                    evidence.append({
                        "source": source, "line": index, "text": line,
                        "category": category, "severity": severity,
                    })
                    complete_footer |= complete and severity == "completion"
                    break

    severities = {match["severity"] for match in evidence}
    if "fatal" in severities:
        status = "fail"
    elif complete_footer and "warning" not in severities and not invalid_log:
        status = "pass"
    else:
        status = "unknown"

    categories = dict.fromkeys(match["category"] for match in evidence)
    next_checks = [NEXT_CHECKS[category] for category in categories if category in NEXT_CHECKS]
    if status == "unknown" and not next_checks:
        next_checks.append("Collect the same run's full stdout, stderr and OUTCAR tail with line attribution.")
    result = {"status": status, "evidence": evidence, "next_checks": next_checks}
    if invalid_log:
        result["issue"] = "Every log requires source, text and valid optional start_line and complete fields."
    return result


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
