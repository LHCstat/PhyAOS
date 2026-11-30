"""Evaluate the example skill against independently supplied textual rules."""

import json
import re
import sys


request = json.load(sys.stdin)
skill = " ".join(request["skill"].replace("`", "").replace("*", "").split())
results = {
    case["id"]: all(re.search(pattern, skill, re.IGNORECASE) for pattern in case["patterns"])
    for case in request["cases"]
}
json.dump({"passes": results}, sys.stdout)
