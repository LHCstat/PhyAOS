"""Enumerate static single and pair vacancies under supplied site permutations."""

from itertools import combinations

from pathlib import Path
import json
import math
import sys


class MissingEvidence(Exception):
    pass


def require(data, field):
    if field not in data:
        raise MissingEvidence(f"Missing {field}.")
    return data[field]


def label(value):
    return isinstance(value, str) and bool(value.strip())


def read_permutations(permutations, species):
    if not isinstance(permutations, list):
        raise ValueError("site_permutations must be an array.")
    indices = set(range(len(species)))
    for index, permutation in enumerate(permutations):
        if (
            not isinstance(permutation, list)
            or len(permutation) != len(species)
            or any(type(target) is not int for target in permutation)
            or set(permutation) != indices
        ):
            raise ValueError(f"site_permutations[{index}] must be a bijection of all site indices.")
        if any(species[source] != species[target] for source, target in enumerate(permutation)):
            raise ValueError(f"site_permutations[{index}] must preserve the species at each site.")
    return permutations


def orbit(seed, permutations):
    members = {seed}
    frontier = [seed]
    while frontier:
        configuration = frontier.pop()
        for permutation in permutations:
            transformed = tuple(sorted(permutation[site] for site in configuration))
            if transformed not in members:
                members.add(transformed)
                frontier.append(transformed)
    return members


def check(data):
    species = require(data, "species")
    target = require(data, "target_species")
    count = require(data, "vacancy_count")
    if not isinstance(species, list) or not species or not all(map(label, species)):
        raise ValueError("species must be a nonempty array of site species labels.")
    if not label(target):
        raise ValueError("target_species must be a nonempty species label.")
    if type(count) is not int or count not in (1, 2):
        raise ValueError("vacancy_count must be 1 or 2.")
    permutations = read_permutations(data.get("site_permutations", []), species)
    eligible = [index for index, element in enumerate(species) if element == target]
    if len(eligible) < count:
        raise ValueError("There are too few sites of target_species for vacancy_count.")

    configurations = []
    seen = set()
    for candidate in combinations(eligible, count):
        if candidate in seen:
            continue
        # Combinations are lexicographic, so the first unseen member is the representative.
        members = orbit(candidate, permutations)
        if permutations:
            seen.update(members)
        configurations.append({"sites": list(candidate), "multiplicity": len(members)})
    raw_count = math.comb(len(eligible), count)
    return {
        "status": "pass",
        "raw_configuration_count": raw_count,
        "configurations": configurations,
        "symmetry_reduced": len(configurations) < raw_count,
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
    except (MissingEvidence, OSError) as exc:
        output = json.dumps({"status": "unknown", "reason": str(exc)})
    except (ValueError, OverflowError, RecursionError) as exc:
        output = json.dumps({"status": "fail", "reason": str(exc)})
    print(output)


if __name__ == "__main__":
    main()
