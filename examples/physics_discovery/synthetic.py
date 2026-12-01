"""Print a synthetic periodic Ni–O dataset with a known vacancy-pair energy law."""

import argparse
import json
from pathlib import Path


def structure(distance, width):
    return {
        "cell_angstrom": [[4, 0, 0], [0, width, 0], [0, 0, 10]],
        "sites": [
            {"element": "Ni", "fractional": [0, 0.5, 0.5]},
            {"element": "O", "fractional": [0.45, 0.5 + 0.3 / width, 0.5]},
        ],
        "vacancies_fractional": [
            [0, 0.5 + 1.5 / width, 0.5],
            [0, 0.5 + (1.5 + distance) / width, 0.5],
        ],
    }


def dataset():
    groups = [
        ("train-a", "train", 10, (0.8, 1.2, 1.9)),
        ("train-b", "train", 12, (1.1, 1.5, 2.1)),
        ("train-c", "train", 14, (0.9, 1.7, 2.4)),
        ("held-d", "holdout", 16, (1.4, 2.7, 3.2)),
    ]
    return {
        "target_reference": "synthetic vacancy-pair energy",
        "provenance": {"source": {"classification": "synthetic"}},
        "samples": [
            {"id": f"{group}-{index}", "group": group, "split": split,
             "structure": structure(distance, width), "energy_ev": 1.1 + 2.6 / distance ** 2}
            for group, split, width, distances in groups
            for index, distance in enumerate(distances)
        ],
        "candidate_configurations": [
            {"id": "new-cell", "structure": structure(3.8, 18)},
            {"id": "different-pair", "structure": structure(1.6, 18)},
        ],
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", nargs="?", type=Path)
    output = parser.parse_args().output
    content = json.dumps(dataset(), indent=2) + "\n"
    if output is None:
        print(content, end="")
    else:
        with output.open("x", encoding="utf-8", newline="\n") as stream:
            stream.write(content)
