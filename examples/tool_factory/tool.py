"""Compute distinct site pairs and coordination numbers in a periodic cell."""

import json
from math import hypot, remainder
import sys


def coordination(cell_lengths, positions, cutoff):
    # Reduce each site first so a large lattice translation cannot erase a
    # small coordinate when the two sites are subtracted.
    positions = [tuple(remainder(coordinate, length)
                       for coordinate, length in zip(position, cell_lengths, strict=True))
                 for position in positions]
    pairs = []
    counts = [0] * len(positions)
    for left, position in enumerate(positions):
        for right in range(left + 1, len(positions)):
            # IEEE remainder picks the displacement to the nearest periodic image.
            displacement = (
                remainder(first - second, length)
                for first, second, length in zip(position, positions[right], cell_lengths, strict=True)
            )
            if hypot(*displacement) <= cutoff:
                pairs.append([left, right])
                counts[left] += 1
                counts[right] += 1
    return {"pairs": pairs, "coordination_numbers": counts}


if __name__ == "__main__":
    json.dump(coordination(**json.load(sys.stdin)), sys.stdout)
