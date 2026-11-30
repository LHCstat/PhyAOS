"""Baseline predictor for the quadratic example."""

import json
import sys


def main():
    inputs = json.load(sys.stdin)
    json.dump([0 for _ in inputs], sys.stdout)
    print()


if __name__ == "__main__":
    main()
