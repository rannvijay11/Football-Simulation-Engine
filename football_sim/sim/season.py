from __future__ import annotations

import math
import random
from dataclasses import dataclass
from typing import Any, Callable, Sequence

from ..data.models import MatchResult, TableRow
from ..fixtures import Fixture, generate_fixtures
from ..ratings.models import StrengthModel
from ..utils.rng import make_rng
from .match import MatchSimulator


@dataclass
class SeasonResult:
    table: list[TableRow]
    results: list[MatchResult]
    fixtures: list[Fixture]

    @property
    def champion(self) -> str:
        return self.table[0].team if self.table else ""

    def as_dict(self) -> dict[str, Any]:
        return {
            "champion": self.champion,
            "table": [row.as_dict() for row in self.table],
            "results": [
                {
                    "home": result.home,
                    "away": result.away,
                    "home_goals": result.home_goals,
                    "away_goals": result.away_goals,
                }
                for result in self.results
            ],
        }


@dataclass
class TeamProjection:
    team: str
    title_probability: float
    top_n_probability: float
    relegation_probability: float
    average_points: float
    average_position: float
    points_std: float
    title_count: int = 0
    top_n_count: int = 0
    relegation_count: int = 0

    def as_dict(self) -> dict[str, Any]:
        return {
            "team": self.team,
            "title_probability": self.title_probability,
            "top_n_probability": self.top_n_probability,
            "relegation_probability": self.relegation_probability,
            "average_points": self.average_points,
            "average_position": self.average_position,
            "points_std": self.points_std,
            "title_count": self.title_count,
            "top_n_count": self.top_n_count,
            "relegation_count": self.relegation_count,
        }


class LeagueTable:
    """A simple league table with points, goal difference and goals scored."""

    def __init__(self, teams: Sequence[str]) -> None:
        self.rows: dict[str, TableRow] = {team: TableRow(team=team) for team in teams}
        if len(self.rows) != len(teams):
            raise ValueError("team names must be unique")

    def record(self, home: str, away: str, home_goals: int, away_goals: int) -> None:
        try:
            self.rows[home].record(home_goals, away_goals)
            self.rows[away].record(away_goals, home_goals)
        except KeyError as exc:
            raise KeyError(f"team {exc.args[0]!r} is not in this table") from exc

    def sorted_rows(self) -> list[TableRow]:
        return sorted(
            self.rows.values(),
            key=lambda row: (-row.points, -row.goal_difference, -row.goals_for, row.team),
        )

    def as_dicts(self) -> list[dict[str, Any]]:
        return [row.as_dict() for row in self.sorted_rows()]

    @property
    def champion(self) -> str:
        rows = self.sorted_rows()
        return rows[0].team if rows else ""


class SeasonSimulator:
    """Simulate a league season, or thousands of them."""

    def __init__(
        self,
        model: StrengthModel,
        teams: Sequence[str],
        *,
        fixtures: Sequence[Fixture] | None = None,
        rng: random.Random | None = None,
        double: bool = True,
    ) -> None:
        if len(teams) < 2:
            raise ValueError("at least two teams are needed")
        self.teams = list(teams)
        self.model = model
        self.rng = rng or make_rng()
        self.fixtures = list(fixtures) if fixtures is not None else generate_fixtures(
            self.teams, double=double
        )
        self.match_simulator = MatchSimulator(model, rng=self.rng)

    def simulate(self, include_results: bool = True) -> SeasonResult:
        table = LeagueTable(self.teams)
        results: list[MatchResult] = []

        for fixture in self.fixtures:
            home_goals, away_goals = self.match_simulator.sample_score(fixture.home, fixture.away)
            table.record(fixture.home, fixture.away, home_goals, away_goals)
            if include_results:
                results.append(
                    MatchResult(
                        home=fixture.home,
                        away=fixture.away,
                        home_goals=home_goals,
                        away_goals=away_goals,
                    )
                )

        return SeasonResult(
            table=table.sorted_rows(),
            results=results,
            fixtures=self.fixtures,
        )

    def monte_carlo(
        self,
        simulations: int,
        *,
        top_n: int = 4,
        relegation_n: int = 3,
        progress: Callable[[int, int], None] | None = None,
    ) -> list[TeamProjection]:
        """Run many seasons and return per-team probability estimates."""
        if simulations <= 0:
            raise ValueError("simulations must be positive")
        if top_n < 0 or top_n > len(self.teams):
            raise ValueError("top_n must be between 0 and the number of teams")
        if relegation_n < 0 or relegation_n > len(self.teams):
            raise ValueError("relegation_n must be between 0 and the number of teams")
        if top_n + relegation_n > len(self.teams):
            raise ValueError("top_n + relegation_n cannot exceed the number of teams")

        title_counts = {team: 0 for team in self.teams}
        top_counts = {team: 0 for team in self.teams}
        relegation_counts = {team: 0 for team in self.teams}
        points_sum = {team: 0 for team in self.teams}
        points_squared_sum = {team: 0 for team in self.teams}
        position_sum = {team: 0 for team in self.teams}

        for simulation in range(simulations):
            table = LeagueTable(self.teams)
            for fixture in self.fixtures:
                home_goals, away_goals = self.match_simulator.sample_score(
                    fixture.home, fixture.away
                )
                table.record(fixture.home, fixture.away, home_goals, away_goals)

            rows = table.sorted_rows()
            title_counts[rows[0].team] += 1

            for position, row in enumerate(rows, start=1):
                points_sum[row.team] += row.points
                points_squared_sum[row.team] += row.points * row.points
                position_sum[row.team] += position

            for row in rows[:top_n]:
                top_counts[row.team] += 1
            for row in rows[-relegation_n:] if relegation_n else []:
                relegation_counts[row.team] += 1

            if progress is not None and (
                simulation == 0 or (simulation + 1) % max(1, simulations // 10) == 0
            ):
                progress(simulation + 1, simulations)

        projections: list[TeamProjection] = []
        for team in self.teams:
            average_points = points_sum[team] / simulations
            variance = max(points_squared_sum[team] / simulations - average_points**2, 0.0)
            projections.append(
                TeamProjection(
                    team=team,
                    title_probability=title_counts[team] / simulations,
                    top_n_probability=top_counts[team] / simulations,
                    relegation_probability=relegation_counts[team] / simulations,
                    average_points=average_points,
                    average_position=position_sum[team] / simulations,
                    points_std=math.sqrt(variance),
                    title_count=title_counts[team],
                    top_n_count=top_counts[team],
                    relegation_count=relegation_counts[team],
                )
            )

        projections.sort(key=lambda projection: (projection.average_position, projection.team))
        return projections
