"""Independent scorer for the quadratic example."""

import json
import sys


def main():
    request = json.load(sys.stdin)
    cases, predictions = request["cases"], request["predictions"]
    if not isinstance(predictions, list) or len(predictions) != len(cases):
        raise ValueError("Expected one prediction for every input")
    error = sum(abs(value - (x * x + 2 * x + 3)) for x, value in zip(cases, predictions))
    json.dump({"score": error, "metrics": {"cases": len(cases)}}, sys.stdout)
    print()


if __name__ == "__main__":
    main()
