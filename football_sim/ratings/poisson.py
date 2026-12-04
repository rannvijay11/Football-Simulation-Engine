from __future__ import annotations

import math
import random
from bisect import bisect_right
from dataclasses import dataclass
from typing import Iterable

from ..config import MAX_GOALS


def poisson_pmf(k: int, lam: float) -> float:
    """Probability of exactly ``k`` events when the mean is ``lam``."""
    if k < 0:
        return 0.0
    if lam <= 0:
        return 1.0 if k == 0 else 0.0
    return math.exp(-lam + k * math.log(lam) - math.lgamma(k + 1))


def poisson_cdf(max_k: int, lam: float) -> list[float]:
    """Cumulative probabilities for 0..max_k."""
    cdf: list[float] = []
    running = 0.0
    for k in range(max_k + 1):
        running += poisson_pmf(k, lam)
        cdf.append(running)
    # Guard against tiny floating-point drift so the last entry is exactly 1.
    if cdf:
        cdf[-1] = 1.0
    return cdf


def sample_poisson(lam: float, rng: random.Random) -> int:
    """Draw a Poisson variate.

    Knuth's method is used for the small means typical in football.  The
    normal approximation handles unusually large values without underflow.
    """
    if lam <= 0:
        return 0
    if lam > 40:
        return max(0, int(round(rng.gauss(lam, math.sqrt(lam)))))

    limit = math.exp(-lam)
    k = 0
    product = 1.0
    while True:
        k += 1
        product *= rng.random()
        if product <= limit:
            return k - 1


def dixon_coles_tau(x: int, y: int, lam: float, mu: float, rho: float) -> float:
    """Dixon-Coles low-score correction factor.

    ``lam`` is the home expected goals and ``mu`` the away expected goals.
    The factor is 1.0 for every scoreline except 0-0, 1-0, 0-1 and 1-1.
    """
    if x == 0 and y == 0:
        value = 1.0 - lam * mu * rho
    elif x == 0 and y == 1:
        value = 1.0 + lam * rho
    elif x == 1 and y == 0:
        value = 1.0 + mu * rho
    elif x == 1 and y == 1:
        value = 1.0 - rho
    else:
        value = 1.0
    # A negative correction would make a probability negative.  Clamp it
    # rather than crashing on an extreme parameter combination.
    return max(value, 1e-12)


def build_score_matrix(
    lam_home: float,
    lam_away: float,
    rho: float = 0.0,
    max_goals: int = MAX_GOALS,
) -> list[list[float]]:
    """Return a normalised joint probability matrix P(home_goals, away_goals)."""
    home_pmf = [poisson_pmf(k, lam_home) for k in range(max_goals + 1)]
    away_pmf = [poisson_pmf(k, lam_away) for k in range(max_goals + 1)]

    matrix: list[list[float]] = []
    total = 0.0
    for x in range(max_goals + 1):
        row: list[float] = []
        for y in range(max_goals + 1):
            p = home_pmf[x] * away_pmf[y] * dixon_coles_tau(x, y, lam_home, lam_away, rho)
            row.append(p)
            total += p
        matrix.append(row)

    if total <= 0:
        # Degenerate fallback: put all mass on 0-0.
        matrix = [[0.0] * (max_goals + 1) for _ in range(max_goals + 1)]
        matrix[0][0] = 1.0
        return matrix

    for x in range(max_goals + 1):
        for y in range(max_goals + 1):
            matrix[x][y] /= total
    return matrix


@dataclass(frozen=True)
class ScoreDistribution:
    """A flat, sampleable distribution over scorelines."""

    scores: tuple[tuple[int, int], ...]
    probs: tuple[float, ...]
    cdf: tuple[float, ...]

    @classmethod
    def from_matrix(cls, matrix: Iterable[Iterable[float]]) -> "ScoreDistribution":
        scores: list[tuple[int, int]] = []
        probs: list[float] = []
        cdf: list[float] = []
        running = 0.0
        for x, row in enumerate(matrix):
            for y, p in enumerate(row):
                if p <= 0:
                    continue
                scores.append((x, y))
                probs.append(p)
                running += p
                cdf.append(running)

        if not scores:
            return cls(((0, 0),), (1.0,), (1.0,))

        # Normalise the final CDF entry exactly to 1.0.
        if cdf[-1] != 1.0:
            scale = 1.0 / cdf[-1]
            probs = [p * scale for p in probs]
            cdf = [c * scale for c in cdf]
            cdf[-1] = 1.0
        return cls(tuple(scores), tuple(probs), tuple(cdf))

    def sample(self, rng: random.Random) -> tuple[int, int]:
        index = bisect_right(self.cdf, rng.random())
        if index >= len(self.scores):
            index = len(self.scores) - 1
        return self.scores[index]

    def outcome_probabilities(self) -> tuple[float, float, float]:
        home = draw = away = 0.0
        for (x, y), p in zip(self.scores, self.probs):
            if x > y:
                home += p
            elif x < y:
                away += p
            else:
                draw += p
        return home, draw, away

    def top_scorelines(self, limit: int = 5) -> list[tuple[tuple[int, int], float]]:
        ranked = sorted(zip(self.scores, self.probs), key=lambda item: item[1], reverse=True)
        return ranked[:limit]


def build_score_distribution(
    lam_home: float,
    lam_away: float,
    rho: float = 0.0,
    max_goals: int = MAX_GOALS,
) -> ScoreDistribution:
    return ScoreDistribution.from_matrix(
        build_score_matrix(lam_home, lam_away, rho=rho, max_goals=max_goals)
    )
