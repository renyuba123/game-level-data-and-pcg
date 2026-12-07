"""Fixed-budget paired schedules for the three Phase 7.3 groups."""
from collections import Counter
from random import Random

from .coarse_schedule import SCALES, ledger


def schedules(config):
    count = config["generations"]
    size = config["offspring_per_generation"]
    seed = config["optimizer_seed"]
    coarse = ledger(config["phases"], count, size, seed)
    if len(coarse) != count:
        raise ValueError("phase_mapping_does_not_cover_generations")
    total = Counter(scale for row in coarse for scale in row["slots"])
    # Distribute each scale's cumulative target over generations using integer
    # discrepancy, while respecting the fixed capacity of every generation.
    used = Counter()
    fixed = []
    for generation in range(1, count + 1):
        row = []
        for _ in range(size):
            candidates = [s for s in SCALES if used[s] < total[s]]
            scale = max(candidates, key=lambda s: (total[s] * (len(fixed) * size + len(row) + 1)
                                                   - used[s] * count * size, -SCALES.index(s)))
            row.append(scale)
            used[scale] += 1
        Random(f"{seed}:fixed:{generation}").shuffle(row)
        fixed.append(row)
    if used != total:
        raise ValueError("fixed_and_coarse_quotas_differ")
    return {
        "A": [["small"] * size for _ in range(count)],
        "B": fixed,
        "C": [row["slots"] for row in coarse],
    }
