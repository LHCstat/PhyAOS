"""Score shortest distances against a reference Bellman–Ford implementation."""

import json
import sys


def distance(query):
    values = [None] * query["n"]
    values[query["source"]] = 0
    for _ in range(query["n"] - 1):
        for source, target, weight in query["edges"]:
            if values[source] is None:
                continue
            candidate = values[source] + weight
            if values[target] is None or candidate < values[target]:
                values[target] = candidate
    return values[query["target"]]


request = json.load(sys.stdin)
cases, predictions = request["cases"], request["predictions"]
if not isinstance(predictions, list) or len(predictions) != len(cases):
    raise ValueError("Expected one distance per graph query")
if any(value is not None and (type(value) is not int or value < 0) for value in predictions):
    raise ValueError("Distances must be nonnegative integers or null")
expected = [distance(query) for query in cases]
errors = sum(value != target for value, target in zip(predictions, expected))
false_reachable = sum(value is not None and target is None for value, target in zip(predictions, expected))
json.dump({"score": errors, "metrics": {"false_reachable": false_reachable}}, sys.stdout)
