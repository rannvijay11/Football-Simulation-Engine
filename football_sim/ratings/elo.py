from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Iterable

from ..data.models import Match


@dataclass
class EloRatings:
    """A simple, well-understood baseline rating system.

    Elo is not the main match model here, but it is useful as a sanity
    check and as a fallback when only results (not attack/defense ratings)
    are available.
    """

    ratings: dict[str, float] = field(default_factory=dict)
    home_advantage: float = 60.0
    k_factor: float = 20.0

    def rating(self, team: str, default: float = 1500.0) -> float:
        return self.ratings.get(team, default)

    def expected_home_score(self, home: str, away: str) -> float:
        difference = self.rating(home) + self.home_advantage - self.rating(away)
        return 1.0 / (1.0 + 10.0 ** (-difference / 400.0))

    def update(self, home: str, away: str, home_goals: int, away_goals: int) -> None:
        home_rating = self.rating(home)
        away_rating = self.rating(away)
        expected = self.expected_home_score(home, away)

        if home_goals > away_goals:
            actual = 1.0
        elif home_goals < away_goals:
            actual = 0.0
        else:
            actual = 0.5

        # Margin-of-victory multiplier, dampened so a 5-0 does not cause a
        # wild swing.  The formula is based on the World Football Elo model.
        goal_difference = abs(home_goals - away_goals)
        margin = 1.0
        if goal_difference == 2:
            margin = 1.5
        elif goal_difference >= 3:
            margin = (11.0 + goal_difference) / 8.0

        change = self.k_factor * margin * (actual - expected)
        self.ratings[home] = home_rating + change
        self.ratings[away] = away_rating - change

    def update_many(self, matches: Iterable[Match]) -> None:
        for match in matches:
            self.update(match.home, match.away, match.home_goals, match.away_goals)

    @classmethod
    def from_matches(
        cls,
        matches: Iterable[Match],
        initial: float = 1500.0,
        home_advantage: float = 60.0,
        k_factor: float = 20.0,
    ) -> "EloRatings":
        ratings = cls(home_advantage=home_advantage, k_factor=k_factor)
        for match in matches:
            ratings.ratings.setdefault(match.home, initial)
            ratings.ratings.setdefault(match.away, initial)
            ratings.update(match.home, match.away, match.home_goals, match.away_goals)
        return ratings

    def as_dict(self) -> dict[str, float]:
        return dict(sorted(self.ratings.items(), key=lambda item: item[1], reverse=True))
