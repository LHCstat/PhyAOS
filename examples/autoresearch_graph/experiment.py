"""Baseline that predicts no path for nontrivial queries."""

import json
import sys


json.dump([0 if query["source"] == query["target"] else None
           for query in json.load(sys.stdin)], sys.stdout)
