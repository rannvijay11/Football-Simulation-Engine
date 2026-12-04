from __future__ import annotations

import math
import random
from collections import defaultdict
from typing import Any

from ..config import (
    AVG_XG,
    MAX_STOPPAGE,
    MIN_STOPPAGE,
    PLAYBYPLAY_GOAL_CALIBRATION,
    XG_ALPHA,
    XG_BETA,
)
from ..data.models import Event, MatchResult, Player, Team
from ..ratings.models import StrengthModel
from ..ratings.poisson import sample_poisson
from ..utils.rng import make_rng, weighted_choice

POSITION_SHOT_WEIGHT = {"GK": 0.01, "DF": 0.45, "MF": 2.0, "FW": 4.0}
POSITION_ASSIST_WEIGHT = {"GK": 0.05, "DF": 1.0, "MF": 3.0, "FW": 2.0}
POSITION_GOAL_LABEL = {"GK": "goalkeeper", "DF": "defender", "MF": "midfielder", "FW": "forward"}


class PlayByPlaySimulator:
    """Minute-by-minute match engine.

    Goal expectation is calibrated to the same ``lambda`` values as the
    fast scoreline model: the number of chances is ``lambda / mean_xg`` and
    each chance converts with its sampled xG.  The engine therefore adds
    narrative (shots, scorers, cards, possession) without changing the
    underlying expected-goal level.
    """

    def __init__(
        self,
        model: StrengthModel,
        teams: dict[str, Team],
        rng: random.Random | None = None,
    ) -> None:
        self.model = model
        self.teams = teams
        self.rng = rng or make_rng()

    def simulate(self, home: str, away: str) -> MatchResult:
        home_team = self._team(home)
        away_team = self._team(away)
        lam_home, lam_away = self.model.expected_goals(home, away)

        # Per-minute chance intensities.  Dividing by the mean xG makes the
        # expected number of goals equal to lambda.
        home_chance_rate = (
            max(lam_home, 0.01) / AVG_XG / 90.0 * PLAYBYPLAY_GOAL_CALIBRATION
        )
        away_chance_rate = (
            max(lam_away, 0.01) / AVG_XG / 90.0 * PLAYBYPLAY_GOAL_CALIBRATION
        )

        possession_edge = self._possession_edge(home_team, away_team)
        home_possession_minutes = 0
        total_minutes = 0

        score = {home: 0, away: 0}
        shots = {home: 0, away: 0}
        shots_on_target = {home: 0, away: 0}
        xg = {home: 0.0, away: 0.0}
        corners = {home: 0, away: 0}
        fouls = {home: 0, away: 0}
        yellows = {home: 0, away: 0}
        reds = {home: 0, away: 0}
        red_card = {home: False, away: False}

        events: list[Event] = [
            Event(minute=0, team=home, kind="kickoff", detail="Kick-off"),
        ]

        stoppage = self.rng.randint(MIN_STOPPAGE, MAX_STOPPAGE)
        last_minute = 90 + stoppage

        for minute in range(1, last_minute + 1):
            total_minutes += 1

            # Possession is tracked separately from chances.  It is mostly
            # cosmetic, but it makes the match stats feel like football.
            if self.rng.random() < self._home_possession_probability(
                home_team, away_team, possession_edge
            ):
                home_possession_minutes += 1

            # A red card changes the rest of the match.
            for team in (home, away):
                if not red_card[team] and self.rng.random() < 0.00060:
                    red_card[team] = True
                    reds[team] += 1
                    player = self._pick_player(team, kind="card")
                    events.append(
                        Event(
                            minute=minute,
                            team=team,
                            kind="red_card",
                            player=player,
                            detail="Sent off",
                        )
                    )

            state_home, state_away = self._state_multipliers(
                score[home], score[away], minute, red_card[home], red_card[away]
            )

            for team, base_rate, state_multiplier in (
                (home, home_chance_rate, state_home),
                (away, away_chance_rate, state_away),
            ):
                rate = base_rate * state_multiplier
                for _ in range(sample_poisson(rate, self.rng)):
                    xg_value = min(0.92, max(0.005, self.rng.betavariate(XG_ALPHA, XG_BETA)))
                    xg[team] += xg_value
                    shots[team] += 1

                    is_goal = self.rng.random() < xg_value
                    on_target_probability = min(0.95, 0.18 + 1.25 * xg_value)
                    # A goal is always on target, even if the independent
                    # on-target draw would have said otherwise.
                    on_target = is_goal or self.rng.random() < on_target_probability
                    if on_target:
                        shots_on_target[team] += 1

                    scorer = self._pick_player(team, kind="goal")
                    detail = None
                    if xg_value >= 0.35:
                        detail = "Big chance"

                    events.append(
                        Event(
                            minute=minute,
                            team=team,
                            kind="shot",
                            player=scorer,
                            detail=detail,
                            xg=xg_value,
                        )
                    )

                    if is_goal:
                        score[team] += 1
                        assist = (
                            self._pick_assister(team, scorer)
                            if self.rng.random() < 0.78
                            else None
                        )
                        goal_detail = f"Assist: {assist}" if assist else None
                        events.append(
                            Event(
                                minute=minute,
                                team=team,
                                kind="goal",
                                player=scorer,
                                detail=goal_detail,
                                xg=xg_value,
                            )
                        )

        # Corners and fouls are generated as match totals rather than tied
        # to individual shots; this is closer to real match statistics.
        for team in (home, away):
            corners[team] = sample_poisson(5.2, self.rng)
            fouls[team] = sample_poisson(10.5, self.rng)
            yellows[team] = sample_poisson(1.7, self.rng)

            for _ in range(corners[team]):
                events.append(
                    Event(
                        minute=self.rng.randint(1, last_minute),
                        team=team,
                        kind="corner",
                    )
                )
            for _ in range(yellows[team]):
                events.append(
                    Event(
                        minute=self.rng.randint(1, last_minute),
                        team=team,
                        kind="yellow_card",
                        player=self._pick_player(team, kind="card"),
                    )
                )

        events.append(Event(minute=45, team=home, kind="half_time", detail="Half-time"))
        events.append(
            Event(
                minute=last_minute,
                team=home,
                kind="full_time",
                detail=f"Full-time: {score[home]}-{score[away]}",
            )
        )
        events.sort(key=lambda event: (event.minute, _event_order(event.kind)))

        possession_home = 100.0 * home_possession_minutes / max(total_minutes, 1)
        stats: dict[str, Any] = {
            "possession": {home: round(possession_home, 1), away: round(100.0 - possession_home, 1)},
            "shots": dict(shots),
            "shots_on_target": dict(shots_on_target),
            "xg": {team: round(value, 2) for team, value in xg.items()},
            "corners": dict(corners),
            "fouls": dict(fouls),
            "yellow_cards": dict(yellows),
            "red_cards": dict(reds),
            "stoppage_time": stoppage,
        }

        return MatchResult(
            home=home,
            away=away,
            home_goals=score[home],
            away_goals=score[away],
            events=events,
            stats=stats,
        )

    def _team(self, name: str) -> Team:
        try:
            return self.teams[name]
        except KeyError as exc:
            raise KeyError(f"unknown team {name!r}") from exc

    @staticmethod
    def _possession_edge(home: Team, away: Team) -> float:
        home_ratio = home.attack / max(away.defense, 1e-9)
        away_ratio = away.attack / max(home.defense, 1e-9)
        ratio = home_ratio / max(away_ratio, 1e-9)
        return math.tanh(math.log(ratio)) if ratio > 0 else 0.0

    @staticmethod
    def _home_possession_probability(home: Team, away: Team, edge: float) -> float:
        probability = 0.5 + 0.05 * edge + 0.03
        return max(0.32, min(0.68, probability))

    @staticmethod
    def _state_multipliers(
        home_goals: int,
        away_goals: int,
        minute: int,
        home_red: bool,
        away_red: bool,
    ) -> tuple[float, float]:
        if home_goals > away_goals:
            home_multiplier, away_multiplier = 0.92, 1.10
        elif home_goals < away_goals:
            home_multiplier, away_multiplier = 1.10, 0.92
        else:
            home_multiplier = away_multiplier = 1.0

        # Late-game urgency: a team that is level or chasing the game pushes.
        if minute >= 80:
            if home_goals <= away_goals:
                home_multiplier *= 1.05
            if away_goals <= home_goals:
                away_multiplier *= 1.05

        if home_red:
            home_multiplier *= 0.72
            away_multiplier *= 1.10
        if away_red:
            away_multiplier *= 0.72
            home_multiplier *= 1.10

        return home_multiplier, away_multiplier

    def _pick_player(self, team: str, kind: str) -> str:
        roster = self.teams[team].players
        if not roster:
            return f"{team} {POSITION_GOAL_LABEL['FW']}"

        if kind == "card":
            weights = [0.9 if player.position == "DF" else 1.0 for player in roster]
        else:
            weights = [
                POSITION_SHOT_WEIGHT.get(player.position, 1.0) * player.finishing
                for player in roster
            ]
        return weighted_choice([player.name for player in roster], weights, self.rng)

    def _pick_assister(self, team: str, scorer: str) -> str | None:
        roster: list[Player] = [p for p in self.teams[team].players if p.name != scorer]
        if not roster:
            return None
        weights = [
            POSITION_ASSIST_WEIGHT.get(player.position, 1.0) * player.creativity
            for player in roster
        ]
        return weighted_choice([player.name for player in roster], weights, self.rng)


def _event_order(kind: str) -> int:
    order = {
        "kickoff": 0,
        "goal": 1,
        "shot": 2,
        "yellow_card": 3,
        "red_card": 4,
        "corner": 5,
        "half_time": 6,
        "full_time": 7,
    }
    return order.get(kind, 9)
