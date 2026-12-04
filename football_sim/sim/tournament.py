from __future__ import annotations

import random
from dataclasses import dataclass, field
from typing import Any, Sequence

from ..ratings.models import StrengthModel
from ..ratings.poisson import build_score_distribution
from ..utils.rng import make_rng
from .match import MatchSimulator


@dataclass
class KnockoutTie:
    home: str
    away: str
    home_goals: int
    away_goals: int
    extra_time_home: int = 0
    extra_time_away: int = 0
    penalties: tuple[int, int] | None = None
    winner: str = ""

    @property
    def scoreline(self) -> str:
        base = f"{self.home} {self.home_goals + self.extra_time_home}-{self.away_goals + self.extra_time_away} {self.away}"
        if self.penalties is not None:
            base += f" ({self.penalties[0]}-{self.penalties[1]} pens)"
        return base

    def as_dict(self) -> dict[str, Any]:
        return {
            "home": self.home,
            "away": self.away,
            "home_goals": self.home_goals,
            "away_goals": self.away_goals,
            "extra_time_home": self.extra_time_home,
            "extra_time_away": self.extra_time_away,
            "penalties": list(self.penalties) if self.penalties else None,
            "winner": self.winner,
            "scoreline": self.scoreline,
        }


@dataclass
class KnockoutRound:
    name: str
    ties: list[KnockoutTie] = field(default_factory=list)

    def as_dict(self) -> dict[str, Any]:
        return {"name": self.name, "ties": [tie.as_dict() for tie in self.ties]}


@dataclass
class TournamentResult:
    rounds: list[KnockoutRound]
    champion: str

    def as_dict(self) -> dict[str, Any]:
        return {
            "champion": self.champion,
            "rounds": [round_.as_dict() for round_ in self.rounds],
        }


class KnockoutSimulator:
    """Single-elimination cup with extra time and penalty shootouts."""

    def __init__(self, model: StrengthModel, rng: random.Random | None = None) -> None:
        self.model = model
        self.rng = rng or make_rng()
        self.match_simulator = MatchSimulator(model, rng=self.rng)

    def simulate(self, teams: Sequence[str], *, randomize: bool = True) -> TournamentResult:
        names = list(teams)
        if len(names) < 2:
            raise ValueError("at least two teams are needed")
        if len(set(names)) != len(names):
            raise ValueError("team names must be unique")

        if randomize:
            self.rng.shuffle(names)

        bracket_size = 1
        while bracket_size < len(names):
            bracket_size *= 2

        # Standard bracket seeding: the top seeds receive the byes and the
        # top two seeds are placed in opposite halves of the draw.
        slots: list[str | None] = [
            names[seed - 1] if seed <= len(names) else None
            for seed in _seed_order(bracket_size)
        ]

        contenders: list[str] = []
        first_round = KnockoutRound(name=_round_name(bracket_size))
        for index in range(0, bracket_size, 2):
            first = slots[index]
            second = slots[index + 1]
            if first is None and second is None:
                continue
            if first is None:
                assert second is not None
                contenders.append(second)
            elif second is None:
                contenders.append(first)
            else:
                tie = self._play_tie(first, second)
                contenders.append(tie.winner)
                first_round.ties.append(tie)

        rounds = [first_round]
        while len(contenders) > 1:
            round_name = _round_name(len(contenders))
            round_ = KnockoutRound(name=round_name)
            next_round: list[str] = []
            for index in range(0, len(contenders), 2):
                if index + 1 >= len(contenders):
                    next_round.append(contenders[index])
                    continue
                tie = self._play_tie(contenders[index], contenders[index + 1])
                round_.ties.append(tie)
                next_round.append(tie.winner)
            rounds.append(round_)
            contenders = next_round

        return TournamentResult(rounds=rounds, champion=contenders[0] if contenders else "")

    def champion_probabilities(
        self,
        teams: Sequence[str],
        simulations: int,
        *,
        randomize: bool = True,
    ) -> list[dict[str, Any]]:
        if simulations <= 0:
            raise ValueError("simulations must be positive")
        counts = {team: 0 for team in teams}
        for _ in range(simulations):
            result = self.simulate(teams, randomize=randomize)
            counts[result.champion] += 1
        return [
            {"team": team, "champion_probability": counts[team] / simulations, "wins": counts[team]}
            for team in sorted(teams, key=lambda name: counts[name], reverse=True)
        ]

    def _play_tie(self, home: str, away: str) -> KnockoutTie:
        home_goals, away_goals = self.match_simulator.sample_score(home, away)
        tie = KnockoutTie(home=home, away=away, home_goals=home_goals, away_goals=away_goals)

        if home_goals == away_goals:
            extra_home, extra_away = self._extra_time_goals(home, away)
            tie.extra_time_home = extra_home
            tie.extra_time_away = extra_away
            total_home = home_goals + extra_home
            total_away = away_goals + extra_away
            if total_home == total_away:
                penalties = self._penalty_shootout()
                tie.penalties = penalties
                tie.winner = home if penalties[0] > penalties[1] else away
            else:
                tie.winner = home if total_home > total_away else away
        else:
            tie.winner = home if home_goals > away_goals else away

        return tie

    def _extra_time_goals(self, home: str, away: str) -> tuple[int, int]:
        lam_home, lam_away = self.model.expected_goals(home, away)
        # 30 minutes at roughly the same rate, with a slight fatigue discount.
        distribution = build_score_distribution(
            lam_home * (30.0 / 90.0) * 0.9,
            lam_away * (30.0 / 90.0) * 0.9,
            rho=self.model.rho,
            max_goals=5,
        )
        return distribution.sample(self.rng)

    def _penalty_shootout(self) -> tuple[int, int]:
        home = away = 0
        for _ in range(5):
            if self.rng.random() < 0.76:
                home += 1
            if self.rng.random() < 0.76:
                away += 1

        while home == away:
            home_scored = self.rng.random() < 0.76
            away_scored = self.rng.random() < 0.76
            if home_scored:
                home += 1
            if away_scored:
                away += 1
        return home, away


def _seed_order(size: int) -> list[int]:
    """Return standard bracket seed positions for a power-of-two size.

    For size 8 this returns ``[1, 8, 4, 5, 2, 7, 3, 6]``, so pairing
    adjacent entries gives 1v8, 4v5, 2v7, 3v6.
    """
    if size < 2 or size & (size - 1):
        raise ValueError("bracket size must be a power of two")
    order = [1]
    while len(order) < size:
        total = len(order) * 2 + 1
        order = [seed for current in order for seed in (current, total - current)]
    return order


def _round_name(teams_remaining: int) -> str:
    if teams_remaining <= 2:
        return "Final"
    if teams_remaining <= 4:
        return "Semi-final"
    if teams_remaining <= 8:
        return "Quarter-final"
    if teams_remaining <= 16:
        return "Round of 16"
    return f"Round of {teams_remaining}"
