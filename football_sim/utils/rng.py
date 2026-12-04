from __future__ import annotations

import random
from typing import Sequence, TypeVar

T = TypeVar("T")


def make_rng(seed: int | None = None) -> random.Random:
    """Return a deterministic RNG when a seed is supplied."""
    return random.Random(seed) if seed is not None else random.Random()


def weighted_choice(items: Sequence[T], weights: Sequence[float], rng: random.Random) -> T:
    """Choose one item with probability proportional to its weight.

    ``weights`` must be non-negative and contain at least one positive value.
    """
    if len(items) != len(weights):
        raise ValueError("items and weights must have the same length")
    if not items:
        raise ValueError("cannot choose from an empty sequence")

    total = float(sum(weights))
    if total <= 0:
        return items[rng.randrange(len(items))]

    threshold = rng.random() * total
    running = 0.0
    for item, weight in zip(items, weights):
        running += weight
        if running >= threshold:
            return item
    return items[-1]
