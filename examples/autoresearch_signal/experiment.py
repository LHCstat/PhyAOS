"""Unfiltered signal baseline."""

import json
import sys


json.dump(json.load(sys.stdin), sys.stdout)
