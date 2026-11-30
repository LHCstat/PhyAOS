"""Score median-filtered sequences against a trusted reference."""

import json
from statistics import median
import sys


request = json.load(sys.stdin)
cases, predictions = request["cases"], request["predictions"]
if not isinstance(predictions, list) or len(predictions) != len(cases):
    raise ValueError("Expected one output series per input")
error = endpoint_changes = 0
for series, output in zip(cases, predictions):
    if not isinstance(output, list) or len(output) != len(series):
        raise ValueError("Mismatched output length")
    if any(type(value) is not int for value in output):
        raise ValueError("Outputs must be integer samples")
    expected = [
        value if i in (0, len(series) - 1) else median(series[i - 1:i + 2])
        for i, value in enumerate(series)
    ]
    error += sum(abs(a - b) for a, b in zip(output, expected))
    endpoint_changes += sum(output[i] != series[i] for i in {0, len(series) - 1}) if series else 0
json.dump({"score": error, "metrics": {"endpoint_changes": endpoint_changes}}, sys.stdout)
