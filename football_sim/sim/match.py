from __future__ import annotations

import random
from collections import Counter
from dataclasses import dataclass, field
from typing import Any

from ..config import MAX_GOALS
from ..data.models import MatchResult
from ..ratings.models import StrengthModel
from ..ratings.poisson import ScoreDistribution, build_score_distribution
from ..utils.rng import make_rng


@dataclass
class MatchForecast:
    """Exact probabilities derived from the scoreline distribution."""

    home: str
    away: str
    home_win: float
    draw: float
    away_win: float
    expected_home_goals: float
    expected_away_goals: float
    over_2_5: float
    both_teams_score: float
    top_scorelines: list[tuple[str, float]] = field(default_factory=list)

    def as_dict(self) -> dict[str, Any]:
        return {
            "home": self.home,
            "away": self.away,
            "home_win": self.home_win,
            "draw": self.draw,
            "away_win": self.away_win,
            "expected_home_goals": self.expected_home_goals,
            "expected_away_goals": self.expected_away_goals,
            "over_2_5": self.over_2_5,
            "both_teams_score": self.both_teams_score,
            "top_scorelines": [
                {"score": score, "probability": probability}
                for score, probability in self.top_scorelines
            ],
        }


@dataclass
class SimulationSummary:
    """Empirical results from running many independent matches."""

    n: int
    home_wins: int
    draws: int
    away_wins: int
    home_goals: int
    away_goals: int
    over_2_5: int
    both_teams_score: int
    scorelines: Counter[str] = field(default_factory=Counter)

    @property
    def home_win_probability(self) -> float:
        return self.home_wins / self.n if self.n else 0.0

    @property
    def draw_probability(self) -> float:
        return self.draws / self.n if self.n else 0.0

    @property
    def away_win_probability(self) -> float:
        return self.away_wins / self.n if self.n else 0.0

    @property
    def average_home_goals(self) -> float:
        return self.home_goals / self.n if self.n else 0.0

    @property
    def average_away_goals(self) -> float:
        return self.away_goals / self.n if self.n else 0.0

    def as_dict(self) -> dict[str, Any]:
        return {
            "simulations": self.n,
            "home_win": self.home_win_probability,
            "draw": self.draw_probability,
            "away_win": self.away_win_probability,
            "average_home_goals": self.average_home_goals,
            "average_away_goals": self.average_away_goals,
            "over_2_5": self.over_2_5 / self.n if self.n else 0.0,
            "both_teams_score": self.both_teams_score / self.n if self.n else 0.0,
            "top_scorelines": [
                {"score": score, "count": count}
                for score, count in self.scorelines.most_common(8)
            ],
        }


class MatchSimulator:
    """Fast scoreline simulator with a per-fixture distribution cache.

    The cache matters for season Monte Carlo: a league with 20 teams only
    has 380 distinct home/away pairings, so the expensive probability
    matrix is built once per pairing and then sampled millions of times.
    """

    def __init__(
        self,
        model: StrengthModel,
        rng: random.Random | None = None,
        max_goals: int = MAX_GOALS,
    ) -> None:
        self.model = model
        self.rng = rng or make_rng()
        self.max_goals = max_goals
        self._cache: dict[tuple[str, str], ScoreDistribution] = {}

    def expected_goals(self, home: str, away: str) -> tuple[float, float]:
        return self.model.expected_goals(home, away)

    def distribution(self, home: str, away: str) -> ScoreDistribution:
        key = (home, away)
        if key not in self._cache:
            lam_home, lam_away = self.expected_goals(home, away)
            self._cache[key] = build_score_distribution(
                lam_home,
                lam_away,
                rho=self.model.rho,
                max_goals=self.max_goals,
            )
        return self._cache[key]

    def sample_score(self, home: str, away: str) -> tuple[int, int]:
        return self.distribution(home, away).sample(self.rng)

    def simulate(self, home: str, away: str) -> MatchResult:
        home_goals, away_goals = self.sample_score(home, away)
        return MatchResult(home=home, away=away, home_goals=home_goals, away_goals=away_goals)

    def forecast(self, home: str, away: str, top_n: int = 6) -> MatchForecast:
        distribution = self.distribution(home, away)
        home_win, draw, away_win = distribution.outcome_probabilities()
        lam_home, lam_away = self.expected_goals(home, away)

        over_2_5 = sum(
            p for (x, y), p in zip(distribution.scores, distribution.probs) if x + y > 2.5
        )
        both_score = sum(
            p for (x, y), p in zip(distribution.scores, distribution.probs) if x > 0 and y > 0
        )
        top_scorelines = [
            (f"{x}-{y}", p) for (x, y), p in distribution.top_scorelines(top_n)
        ]

        return MatchForecast(
            home=home,
            away=away,
            home_win=home_win,
            draw=draw,
            away_win=away_win,
            expected_home_goals=lam_home,
            expected_away_goals=lam_away,
            over_2_5=over_2_5,
            both_teams_score=both_score,
            top_scorelines=top_scorelines,
        )

    def simulate_many(self, home: str, away: str, n: int) -> SimulationSummary:
        if n <= 0:
            raise ValueError("n must be positive")

        summary = SimulationSummary(
            n=n,
            home_wins=0,
            draws=0,
            away_wins=0,
            home_goals=0,
            away_goals=0,
            over_2_5=0,
            both_teams_score=0,
        )
        distribution = self.distribution(home, away)
        sample = distribution.sample
        rng = self.rng

        for _ in range(n):
            home_goals, away_goals = sample(rng)
            summary.home_goals += home_goals
            summary.away_goals += away_goals
            summary.scorelines[f"{home_goals}-{away_goals}"] += 1
            if home_goals > away_goals:
                summary.home_wins += 1
            elif home_goals < away_goals:
                summary.away_wins += 1
            else:
                summary.draws += 1
            if home_goals + away_goals > 2.5:
                summary.over_2_5 += 1
            if home_goals > 0 and away_goals > 0:
                summary.both_teams_score += 1

        return summary
