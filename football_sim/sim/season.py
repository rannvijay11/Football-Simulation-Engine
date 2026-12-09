from __future__ import annotations

import copy
import math
import random
from dataclasses import dataclass, field
from typing import Any, Callable, Sequence

from ..data.models import MatchResult, Player, TableRow, Team
from ..fixtures import Fixture, generate_fixtures
from ..ratings.models import StrengthModel
from ..utils.rng import make_rng
from .match import MatchSimulator
from .playbyplay import PlayByPlaySimulator


@dataclass
class PlayerSeasonStats:
    name: str
    team: str
    position: str
    appearances: int = 0
    minutes: int = 0
    goals: int = 0
    assists: int = 0
    yellow_cards: int = 0
    red_cards: int = 0
    shots: int = 0
    shots_on_target: int = 0
    injuries: int = 0
    avg_rating_sum: float = 0.0
    avg_rating_count: int = 0
    form: float = 1.0
    fitness: float = 1.0
    injured_matches_remaining: int = 0

    @property
    def average_rating(self) -> float:
        return self.avg_rating_sum / self.avg_rating_count if self.avg_rating_count else 0.0

    def as_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "team": self.team,
            "position": self.position,
            "appearances": self.appearances,
            "minutes": self.minutes,
            "goals": self.goals,
            "assists": self.assists,
            "yellow_cards": self.yellow_cards,
            "red_cards": self.red_cards,
            "shots": self.shots,
            "shots_on_target": self.shots_on_target,
            "injuries": self.injuries,
            "average_rating": round(self.average_rating, 2),
            "form": round(self.form, 3),
            "fitness": round(self.fitness, 3),
            "injured_matches_remaining": self.injured_matches_remaining,
        }


@dataclass
class SeasonResult:
    table: list[TableRow]
    results: list[MatchResult]
    fixtures: list[Fixture]
    player_stats: list[PlayerSeasonStats] = field(default_factory=list)
    teams: list[Team] = field(default_factory=list)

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
            "player_stats": [p.as_dict() for p in self.player_stats],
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
    """Simulate a league season, or thousands of them.

    If team objects with player squads are supplied, the season uses the
    play-by-play engine and applies persistent progression (minutes, form,
    fitness, injuries) across fixtures. Monte Carlo mode uses the fast
    scoreline sampler for speed.
    """

    def __init__(
        self,
        model: StrengthModel,
        teams: Sequence[str] | Sequence[Team],
        *,
        fixtures: Sequence[Fixture] | None = None,
        rng: random.Random | None = None,
        double: bool = True,
    ) -> None:
        if len(teams) < 2:
            raise ValueError("at least two teams are needed")
        self.model = model
        self.rng = rng or make_rng()
        # Accept Team objects (for progression) or plain names.
        if teams and isinstance(teams[0], Team):
            self.team_objects = [copy.deepcopy(t) for t in teams]  # type: ignore[arg-type]
            self.teams = [t.name for t in self.team_objects]
        else:
            self.teams = list(teams)  # type: ignore[arg-type]
            self.team_objects = [Team(name=name) for name in self.teams]
        self.team_map = {team.name: team for team in self.team_objects}
        self.fixtures = list(fixtures) if fixtures is not None else generate_fixtures(
            self.teams, double=double
        )
        self.match_simulator = MatchSimulator(model, rng=self.rng)

    def simulate(self, include_results: bool = True, use_playbyplay: bool | None = None) -> SeasonResult:
        table = LeagueTable(self.teams)
        results: list[MatchResult] = []
        stats_map = self._init_player_stats()
        has_players = any(team.players for team in self.team_objects)
        if use_playbyplay is None:
            use_playbyplay = has_players

        for fixture in self.fixtures:
            self._recover_players_before_matchday(fixture.home, fixture.away)
            if use_playbyplay:
                pbp = PlayByPlaySimulator(self.model, self.team_map, rng=self.rng)
                result = pbp.simulate(fixture.home, fixture.away)
                if not include_results:
                    # Keep the match stats: player progression is applied below.
                    result = MatchResult(
                        home=result.home,
                        away=result.away,
                        home_goals=result.home_goals,
                        away_goals=result.away_goals,
                        stats=result.stats,
                    )
                self._apply_progression(result, stats_map)
            else:
                home_goals, away_goals = self.match_simulator.sample_score(fixture.home, fixture.away)
                result = MatchResult(home=fixture.home, away=fixture.away, home_goals=home_goals, away_goals=away_goals)

            table.record(result.home, result.away, result.home_goals, result.away_goals)
            if include_results:
                results.append(result)

        player_stats = list(stats_map.values())
        player_stats.sort(key=lambda p: (-p.goals, -p.assists, -p.minutes, p.team, p.name))
        return SeasonResult(table=table.sorted_rows(), results=results, fixtures=self.fixtures, player_stats=player_stats, teams=self.team_objects)

    def _init_player_stats(self) -> dict[tuple[str, str], PlayerSeasonStats]:
        stats: dict[tuple[str, str], PlayerSeasonStats] = {}
        for team in self.team_objects:
            for player in team.players:
                stats[(team.name, player.name)] = PlayerSeasonStats(
                    name=player.name,
                    team=team.name,
                    position=player.position,
                    form=player.form,
                    fitness=player.fitness,
                    injured_matches_remaining=1 if player.injured else 0,
                )
        return stats

    def _recover_players_before_matchday(self, *team_names: str) -> None:
        # Weekly recovery: fitness bounces back a bit; injuries tick down.
        for name in team_names:
            team = self.team_map.get(name)
            if not team:
                continue
            for player in team.players:
                if player.injured:
                    player.fitness = min(1.0, player.fitness + 0.08)
                    # injury duration tracked in season stats by object identity isn't global; we use fitness+flag
                    if player.fitness >= 0.92:
                        player.injured = False
                else:
                    player.fitness = min(1.0, player.fitness + 0.06)
                # small form regression toward 1.0
                player.form = max(0.7, min(1.3, player.form + (1.0 - player.form) * 0.1))

    def _apply_progression(self, result: MatchResult, stats_map: dict[tuple[str, str], PlayerSeasonStats]) -> None:
        for team_name in (result.home, result.away):
            team = self.team_map.get(team_name)
            if not team:
                continue
            players_stats = result.stats.get("players", {}).get(team_name, []) if result.stats else []
            by_name = {p.get("name"): p for p in players_stats}
            conceded = result.away_goals if team_name == result.home else result.home_goals
            scored = result.home_goals if team_name == result.home else result.away_goals
            won = scored > conceded
            drew = scored == conceded
            for player in team.players:
                ps = stats_map.setdefault((team_name, player.name), PlayerSeasonStats(player.name, team_name, player.position, form=player.form, fitness=player.fitness))
                row = by_name.get(player.name)
                if row:
                    minutes = int(row.get("minutes", 0) or 0)
                    ps.appearances += 1 if minutes > 0 else 0
                    ps.minutes += minutes
                    ps.goals += int(row.get("goals", 0) or 0)
                    ps.assists += int(row.get("assists", 0) or 0)
                    ps.yellow_cards += int(row.get("yellow_cards", 0) or 0)
                    ps.red_cards += int(row.get("red_cards", 0) or 0)
                    ps.shots += int(row.get("shots", 0) or 0)
                    ps.shots_on_target += int(row.get("shots_on_target", 0) or 0)
                    ps.injuries += 1 if row.get("injured") else 0
                    rating = float(row.get("rating", 0.0) or 0.0)
                    if rating:
                        ps.avg_rating_sum += rating
                        ps.avg_rating_count += 1
                    # persistent updates
                    fatigue_cost = min(0.12, minutes / 900.0)
                    player.fitness = max(0.68, min(1.0, player.fitness - fatigue_cost + 0.04))
                    # form responds to rating/result
                    delta = 0.0
                    if rating:
                        delta += (rating - 6.6) * 0.025
                    if won:
                        delta += 0.012
                    elif not drew:
                        delta -= 0.008
                    player.form = max(0.75, min(1.3, player.form + delta))
                    if row.get("injured"):
                        player.injured = True
                        player.fitness = min(player.fitness, 0.78)
                        ps.injured_matches_remaining = max(ps.injured_matches_remaining, 1)
                else:
                    # did not play: recover a bit
                    player.fitness = min(1.0, player.fitness + 0.04)
                    player.form = max(0.7, min(1.3, player.form + (1.0 - player.form) * 0.05))
                ps.form = player.form
                ps.fitness = player.fitness
                if not player.injured:
                    ps.injured_matches_remaining = 0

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
