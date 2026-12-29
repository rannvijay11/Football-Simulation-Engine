from __future__ import annotations

import math
import random
import hashlib
from dataclasses import dataclass, field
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
DEFAULT_LINEUP = {"GK": 1, "DF": 4, "MF": 3, "FW": 3}
MAX_SUBS = 5
SUB_WINDOWS = 3


@dataclass
class ActivePlayer:
    player: Player
    on_pitch: bool = False
    minute_on: int | None = None
    minutes_played: int = 0
    goals: int = 0
    assists: int = 0
    shots: int = 0
    shots_on_target: int = 0
    yellows: int = 0
    red: bool = False
    injured_off: bool = False
    fatigue: float = 1.0  # 1.0 fresh -> lower as tired

    @property
    def name(self) -> str:
        return self.player.name

    @property
    def position(self) -> str:
        return self.player.position

    def availability_score(self) -> float:
        form = max(0.5, min(1.5, self.player.form))
        fitness = max(0.5, min(1.2, self.player.fitness))
        injury_penalty = 0.0 if not self.player.injured else 999.0
        return self.player.overall * form * fitness - injury_penalty


class PlayByPlaySimulator:
    """Minute-by-minute match engine.

    Goal expectation is calibrated to the same ``lambda`` values as the
    fast scoreline model. The engine adds narrative (shots, scorers,
    cards, possession, substitutions, fatigue, injuries) without changing
    the underlying expected-goal level too much.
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

    def simulate(
        self,
        home: str,
        away: str,
        *,
        preferred_lineups: dict[str, list[str]] | None = None,
    ) -> MatchResult:
        """Simulate one match.

        ``preferred_lineups`` optionally maps a team name to the manager's
        chosen starting XI.  It is additive to the normal selection logic, so
        existing callers keep the automatic best-available lineup.  Manager
        selections change the player-level factors (and can therefore change
        the scoreline) without changing the team-strength model.
        """
        home_team = self._team(home)
        away_team = self._team(away)
        lam_home, lam_away = self.model.expected_goals(home, away)

        lineups = preferred_lineups or {}
        home_state = self._prepare_team_state(home_team, lineups.get(home))
        away_state = self._prepare_team_state(away_team, lineups.get(away))

        home_chance_rate = max(lam_home, 0.01) / AVG_XG / 90.0 * PLAYBYPLAY_GOAL_CALIBRATION
        away_chance_rate = max(lam_away, 0.01) / AVG_XG / 90.0 * PLAYBYPLAY_GOAL_CALIBRATION

        score = {home: 0, away: 0}
        shots = {home: 0, away: 0}
        shots_on_target = {home: 0, away: 0}
        xg = {home: 0.0, away: 0.0}
        corners = {home: 0, away: 0}
        fouls = {home: 0, away: 0}
        yellows = {home: 0, away: 0}
        reds = {home: 0, away: 0}
        subs_used = {home: 0, away: 0}
        sub_windows_used = {home: 0, away: 0}
        injuries = {home: 0, away: 0}
        plays: list[dict[str, Any]] = []

        events: list[Event] = [Event(minute=0, team=home, kind="kickoff", detail="Kick-off")]
        events.extend(self._lineup_events(home, home_state))
        events.extend(self._lineup_events(away, away_state))

        stoppage_first = self.rng.randint(1, 3)
        stoppage_second = self.rng.randint(MIN_STOPPAGE, MAX_STOPPAGE)
        total_minutes = 90 + stoppage_second
        home_possession_minutes = 0
        possession_minutes = 0

        for minute in range(1, total_minutes + 1):
            if minute == 45 + stoppage_first + 1:
                # second half starts naturally; no special event needed
                pass

            possession_minutes += 1
            home_pos_prob = self._home_possession_probability(home_state, away_state, minute)
            if self.rng.random() < home_pos_prob:
                home_possession_minutes += 1

            # fatigue tick
            self._tick_fatigue(home_state, minute)
            self._tick_fatigue(away_state, minute)

            # random cards/injuries/subs around live play
            self._maybe_card(home, home_state, minute, events, yellows, reds)
            self._maybe_card(away, away_state, minute, events, yellows, reds)
            self._maybe_injury(home, home_state, minute, events, injuries, subs_used, sub_windows_used)
            self._maybe_injury(away, away_state, minute, events, injuries, subs_used, sub_windows_used)
            self._maybe_tactical_sub(home, home_state, minute, score[home], score[away], events, subs_used, sub_windows_used)
            self._maybe_tactical_sub(away, away_state, minute, score[away], score[home], events, subs_used, sub_windows_used)

            state_home, state_away = self._state_multipliers(
                score[home], score[away], minute, self._is_down_to_ten(home_state), self._is_down_to_ten(away_state)
            )
            home_live = self._live_team_factor(home_state, attack=True)
            away_live = self._live_team_factor(away_state, attack=True)
            home_def_live = self._live_team_factor(home_state, attack=False)
            away_def_live = self._live_team_factor(away_state, attack=False)

            for team_name, team_state, opp_state, base_rate, state_mult, atk_live, def_live_opp in (
                (home, home_state, away_state, home_chance_rate, state_home, home_live, away_def_live),
                (away, away_state, home_state, away_chance_rate, state_away, away_live, home_def_live),
            ):
                rate = base_rate * state_mult * atk_live / max(0.55, def_live_opp)
                for _ in range(sample_poisson(rate, self.rng)):
                    shooter = self._pick_player(team_state, kind="goal")
                    assister = self._pick_assister(team_state, shooter) if shooter else None
                    chance_quality = min(0.95, max(0.02, self.rng.betavariate(XG_ALPHA, XG_BETA)))
                    # Player/defender/keeper influence (phase 3): affects conversion, not baseline chance volume much.
                    finishing = self._player_finishing(shooter)
                    creator = self._player_creativity(assister)
                    defense_pressure = self._defensive_pressure(opp_state)
                    keeper = self._goalkeeper_factor(opp_state)
                    goal_prob = chance_quality * (0.75 + 0.35 * finishing) * (0.90 + 0.15 * creator)
                    goal_prob = goal_prob / max(0.55, 0.70 + 0.35 * defense_pressure) / max(0.60, keeper)
                    goal_prob = max(0.01, min(0.97, goal_prob))

                    xg_value = min(0.98, goal_prob)
                    xg[team_name] += xg_value
                    shots[team_name] += 1
                    if shooter:
                        shooter.shots += 1

                    is_goal = self.rng.random() < goal_prob
                    play_id = f"play-{minute}-{team_name}-{len(plays) + 1}"
                    play = self._build_play_trace(
                        play_id,
                        minute,
                        team_name,
                        team_state,
                        shooter.name if shooter else None,
                        assister.name if assister else None,
                        xg_value,
                        is_goal,
                    )
                    plays.append(play)
                    on_target_probability = min(0.97, 0.18 + 1.15 * xg_value)
                    on_target = is_goal or self.rng.random() < on_target_probability
                    play["on_target"] = on_target
                    play["xgot"] = round(min(0.99, xg_value * 1.35), 3) if on_target else 0.0
                    if on_target:
                        shots_on_target[team_name] += 1
                        if shooter:
                            shooter.shots_on_target += 1

                    detail = "Big chance" if chance_quality >= 0.22 else None
                    events.append(Event(minute=minute, team=team_name, kind="shot", player=shooter.name if shooter else None, detail=detail, xg=xg_value, play_id=play_id))

                    if is_goal:
                        score[team_name] += 1
                        if shooter:
                            shooter.goals += 1
                        if assister and self.rng.random() < 0.80:
                            assister.assists += 1
                            assist_name = assister.name
                        else:
                            assist_name = None
                        events.append(
                            Event(
                                minute=minute,
                                team=team_name,
                                kind="goal",
                                player=shooter.name if shooter else None,
                                detail=f"Assist: {assist_name}" if assist_name else None,
                                xg=xg_value,
                                play_id=play_id,
                            )
                        )

            if minute == 45:
                events.append(Event(minute=45, team=home, kind="half_time", detail=f"Half-time {score[home]}-{score[away]}"))
            if minute == 90:
                events.append(Event(minute=90, team=home, kind="stoppage_time", detail=f"+{stoppage_second} min"))

        # totals/cosmetic stats
        for team_name, team_state in ((home, home_state), (away, away_state)):
            corners[team_name] = sample_poisson(4.8 + 0.8 * self._live_team_factor(team_state, attack=True), self.rng)
            fouls[team_name] = sample_poisson(10.0 + 1.5 * self._discipline_risk(team_state), self.rng)
            # ensure cards are at least what happened
            yellows[team_name] = max(yellows[team_name], sample_poisson(1.2 + 0.8 * self._discipline_risk(team_state), self.rng))
            for _ in range(corners[team_name]):
                events.append(Event(minute=self.rng.randint(1, total_minutes), team=team_name, kind="corner"))
            existing_yellows = sum(1 for e in events if e.team == team_name and e.kind == "yellow_card")
            for _ in range(max(0, yellows[team_name] - existing_yellows)):
                player = self._pick_player(team_state, kind="card")
                if player and not player.red:
                    player.yellows += 1
                    events.append(Event(minute=self.rng.randint(1, total_minutes), team=team_name, kind="yellow_card", player=player.name))
            yellows[team_name] = max(yellows[team_name], sum(1 for p in team_state["roster"] if p.yellows > 0))

        self._finalize_minutes(home_state, total_minutes)
        self._finalize_minutes(away_state, total_minutes)

        # Keep reported card totals consistent with player/event records.
        for team_name, team_state in ((home, home_state), (away, away_state)):
            yellows[team_name] = sum(p.yellows for p in team_state["roster"])
            reds[team_name] = sum(1 for p in team_state["roster"] if p.red)

        events.append(Event(minute=total_minutes, team=home, kind="full_time", detail=f"Full-time: {score[home]}-{score[away]}"))
        events.sort(key=lambda event: (event.minute, _event_order(event.kind)))

        possession_home = 100.0 * home_possession_minutes / max(possession_minutes, 1)
        stats: dict[str, Any] = {
            "possession": {home: round(possession_home, 1), away: round(100.0 - possession_home, 1)},
            "shots": dict(shots),
            "shots_on_target": dict(shots_on_target),
            "xg": {team: round(value, 2) for team, value in xg.items()},
            "corners": dict(corners),
            "fouls": dict(fouls),
            "yellow_cards": dict(yellows),
            "red_cards": dict(reds),
            "substitutions": dict(subs_used),
            "injuries": dict(injuries),
            "stoppage_time": stoppage_second,
            "lineups": {
                home: self._lineup_summary(home_state),
                away: self._lineup_summary(away_state),
            },
            "players": {
                home: self._player_stats(home_state),
                away: self._player_stats(away_state),
            },
            "man_of_the_match": self._man_of_the_match(home, away, home_state, away_state),
            "plays": plays,
        }

        return MatchResult(home=home, away=away, home_goals=score[home], away_goals=score[away], events=events, stats=stats)

    @staticmethod
    def _build_play_trace(
        play_id: str,
        minute: int,
        team_name: str,
        state: dict[str, Any],
        shooter: str | None,
        assister: str | None,
        xg: float,
        goal: bool,
    ) -> dict[str, Any]:
        """Return an original, deterministic ball path for one chance.

        The path is attached to a shot/chance, not fabricated as a full
        passing log for minutes the engine does not model. Coordinates use a
        1000x600 top-down pitch. Trace generation does not consume RNG, so it
        cannot alter the match result stream.
        """
        attack_home = team_name == state["team"].name
        start_x, end_x = (115, 855) if attack_home else (885, 145)
        seed = sum((index + 1) * ord(char) for index, char in enumerate(play_id))
        roster = [p.name for p in state["lineup"] if p.on_pitch and p.name]
        if not roster:
            roster = [shooter or team_name]
        count = 3 + seed % 4
        movements: list[dict[str, Any]] = []
        for index in range(count):
            t = index / max(1, count - 1)
            lateral = ((seed >> (index % 8)) + index * 53) % 190 - 95
            x = round(start_x + (end_x - start_x) * t)
            y = round(max(45, min(555, 300 + lateral * (0.45 + 0.55 * t))))
            if index == count - 1:
                player = shooter or roster[-1]
                action = "Shot" if goal else "Attempt"
            else:
                player = assister if index == count - 2 and assister else roster[(seed + index * 3) % len(roster)]
                action = "Carry" if index == 0 else "Pass"
            movements.append({
                "minute": minute,
                "x": x,
                "y": y,
                "player": player,
                "action": action,
            })
        distance_yards = 0.0
        for first, second in zip(movements, movements[1:]):
            dx_m = (second["x"] - first["x"]) * 105.0 / 1000.0
            dy_m = (second["y"] - first["y"]) * 68.0 / 600.0
            distance_yards += math.hypot(dx_m, dy_m) * 1.09361
        possession_seconds = 55 + seed % 103
        return {
            "id": play_id,
            "minute": minute,
            "team": team_name,
            "shooter": shooter,
            "xg": round(xg, 3),
            "outcome": "goal" if goal else "chance",
            "movements": movements,
            "passes": sum(1 for point in movements if point["action"] == "Pass"),
            "possession_seconds": possession_seconds,
            "distance_yards": round(distance_yards),
            "on_target": False,
            "xgot": 0.0,
        }

    # ---------------- team/state helpers ----------------
    def _team(self, name: str) -> Team:
        try:
            return self.teams[name]
        except KeyError as exc:
            raise KeyError(f"unknown team {name!r}") from exc

    def _prepare_team_state(self, team: Team, preferred: list[str] | None = None) -> dict[str, Any]:
        roster = [ActivePlayer(player=p) for p in team.players] if team.players else []
        available = [p for p in roster if p.player.available]
        unavailable = [p for p in roster if not p.player.available]
        lineup: list[ActivePlayer] = []
        used_names: set[str] = set()
        if preferred:
            by_name = {p.name: p for p in available}
            for name in preferred:
                chosen = by_name.get(str(name))
                if chosen is not None and chosen.name not in used_names and len(lineup) < 11:
                    chosen.on_pitch = True
                    chosen.minute_on = 0
                    used_names.add(chosen.name)
                    lineup.append(chosen)
        for pos, count in DEFAULT_LINEUP.items():
            # A preferred XI replaces the automatic picks for each position;
            # fill only the slots the manager left open.
            count -= sum(1 for p in lineup if p.position == pos)
            if count <= 0:
                continue
            candidates = [p for p in available if p.position == pos and p.name not in used_names]
            candidates.sort(key=lambda p: p.availability_score(), reverse=True)
            take = candidates[:count]
            # fallback: any available
            if len(take) < count:
                others = [p for p in available if p.name not in used_names and p not in take]
                others.sort(key=lambda p: (p.position == pos, p.availability_score()), reverse=True)
                take.extend(others[: count - len(take)])
            for p in take:
                p.on_pitch = True
                p.minute_on = 0
                used_names.add(p.name)
                lineup.append(p)
        # if roster smaller than 11 or missing, just use what we have
        if not lineup and roster:
            for p in roster[:11]:
                p.on_pitch = True
                p.minute_on = 0
                lineup.append(p)
        bench = [p for p in roster if p.name not in {x.name for x in lineup} and p.player.available]
        bench.sort(key=lambda p: p.availability_score(), reverse=True)
        return {
            "team": team,
            "roster": roster,
            "lineup": lineup,
            "bench": bench,
            "unavailable": unavailable,
            "subs_made": 0,
            "sub_windows_used": 0,
        }

    def _lineup_events(self, team_name: str, state: dict[str, Any]) -> list[Event]:
        events: list[Event] = []
        lineup = state["lineup"]
        if not lineup:
            return events
        names = ", ".join(f"{p.name} ({p.position})" for p in lineup)
        events.append(Event(minute=0, team=team_name, kind="lineup", detail=f"Starting XI: {names}"))
        bench = state["bench"]
        if bench:
            bnames = ", ".join(f"{p.name} ({p.position})" for p in bench[:9])
            events.append(Event(minute=0, team=team_name, kind="bench", detail=f"Bench: {bnames}"))
        return events

    def _on_pitch(self, state: dict[str, Any]) -> list[ActivePlayer]:
        return [p for p in state["lineup"] if p.on_pitch and not p.red and not p.injured_off]

    def _is_down_to_ten(self, state: dict[str, Any]) -> bool:
        return any(p.red for p in state["lineup"]) or len(self._on_pitch(state)) < 10

    def _live_team_factor(self, state: dict[str, Any], attack: bool) -> float:
        players = self._on_pitch(state)
        if not players:
            return 1.0
        values = []
        personalities = [self._personality(p.player) for p in players]
        leaders = personalities.count("Leader")
        professionals = personalities.count("Professional")
        unpredictable = personalities.count("Unpredictable")
        # A little unit cohesion matters: leaders/professionals help organise
        # combinations, while a concentration of unpredictable players costs
        # reliability.  This affects the whole on-pitch unit, not just labels.
        cohesion = 1.0 + min(0.04, (leaders + professionals) * 0.004)
        cohesion -= max(0, unpredictable - 2) * 0.006
        for p in players:
            fatigue = max(0.72, p.fatigue)
            if attack:
                v = (0.45 * p.player.finishing + 0.35 * p.player.creativity + 0.20 * p.player.pace) * (0.75 + 0.25 * p.player.form)
            else:
                if p.position == "GK":
                    v = (0.7 * p.player.goalkeeping + 0.3 * p.player.defense)
                else:
                    v = (0.55 * p.player.defense + 0.25 * p.player.pace + 0.20 * p.player.stamina)
            personality = self._personality(p.player)
            # Small, consistent personality effects: personality is not a
            # hidden rating replacement, but it changes how players perform
            # within a unit and how reliable their contribution is.
            if attack:
                v *= {
                    "Leader": 1.025,
                    "Professional": 1.02,
                    "Creative": 1.035,
                    "Competitive": 1.025,
                    "Calm": 1.01,
                    "Unpredictable": 0.985,
                }[personality]
            else:
                v *= {
                    "Leader": 1.025,
                    "Professional": 1.035,
                    "Creative": 0.985,
                    "Competitive": 1.025,
                    "Calm": 1.02,
                    "Unpredictable": 0.975,
                }[personality]
            values.append(v * fatigue)
        avg = sum(values) / len(values)
        # fewer players hurts
        player_count_factor = min(1.0, 0.85 + 0.015 * len(players))
        return max(0.55, min(1.45, avg * player_count_factor * cohesion))

    @staticmethod
    def _personality(player: Player) -> str:
        if player.personality in {
            "Leader", "Professional", "Creative",
            "Competitive", "Calm", "Unpredictable",
        }:
            return player.personality
        profiles = ("Leader", "Professional", "Creative", "Competitive", "Calm", "Unpredictable")
        digest = hashlib.blake2b(player.name.encode("utf-8"), digest_size=2).digest()
        return profiles[int.from_bytes(digest, "big") % len(profiles)]

    def _defensive_pressure(self, state: dict[str, Any]) -> float:
        players = [p for p in self._on_pitch(state) if p.position != "GK"]
        if not players:
            return 1.0
        avg = sum((0.6 * p.player.defense + 0.2 * p.player.pace + 0.2 * p.player.stamina) * max(0.72, p.fatigue) for p in players) / len(players)
        return max(0.6, min(1.5, avg))

    def _goalkeeper_factor(self, state: dict[str, Any]) -> float:
        gks = [p for p in self._on_pitch(state) if p.position == "GK"]
        gk = gks[0] if gks else None
        if not gk:
            return 0.85
        return max(0.6, min(1.6, (0.75 * gk.player.goalkeeping + 0.15 * gk.player.defense + 0.10 * gk.player.pace) * max(0.75, gk.fatigue)))

    def _discipline_risk(self, state: dict[str, Any]) -> float:
        players = self._on_pitch(state)
        if not players:
            return 1.0
        # lower discipline => higher risk
        avg = sum(1.0 / max(0.5, p.player.discipline) for p in players) / len(players)
        return max(0.6, min(1.8, avg))

    def _tick_fatigue(self, state: dict[str, Any], minute: int) -> None:
        for p in self._on_pitch(state):
            stamina = max(0.5, p.player.stamina)
            # Fatigue drops gradually; low stamina drops faster late on.
            drain = 0.0012 + (0.0022 if minute > 60 else 0.0) + max(0.0, (1.0 - stamina) * 0.002)
            p.fatigue = max(0.62, p.fatigue - drain)

    def _home_possession_probability(self, home: dict[str, Any], away: dict[str, Any], minute: int) -> float:
        home_control = self._live_team_factor(home, attack=True) + 0.2 * self._defensive_pressure(home)
        away_control = self._live_team_factor(away, attack=True) + 0.2 * self._defensive_pressure(away)
        base = 0.5 + 0.08 * (home_control - away_control)
        # slight home edge
        base += 0.015
        return max(0.35, min(0.65, base))

    def _state_multipliers(self, home_goals: int, away_goals: int, minute: int, home_red: bool, away_red: bool) -> tuple[float, float]:
        if home_goals > away_goals:
            home_mult, away_mult = 0.93, 1.09
        elif home_goals < away_goals:
            home_mult, away_mult = 1.09, 0.93
        else:
            home_mult = away_mult = 1.0
        if minute >= 75:
            if home_goals <= away_goals:
                home_mult *= 1.05
            if away_goals <= home_goals:
                away_mult *= 1.05
        if home_red:
            home_mult *= 0.78
            away_mult *= 1.08
        if away_red:
            away_mult *= 0.78
            home_mult *= 1.08
        return home_mult, away_mult

    # ---------------- events ----------------
    def _maybe_card(self, team_name: str, state: dict[str, Any], minute: int, events: list[Event], yellows: dict[str, int], reds: dict[str, int]) -> None:
        # Small per-minute chance influenced by discipline.
        risk = self._discipline_risk(state)
        if self.rng.random() < 0.0018 * risk:
            player = self._pick_player(state, kind="card")
            if not player or player.red:
                return
            # second yellow?
            if player.yellows >= 1 and self.rng.random() < 0.35:
                player.yellows += 1
                yellows[team_name] += 1
                player.red = True
                player.on_pitch = False
                if player.minute_on is not None:
                    player.minutes_played += max(0, minute - player.minute_on)
                    player.minute_on = None
                reds[team_name] += 1
                events.append(Event(minute=minute, team=team_name, kind="red_card", player=player.name, detail="Second yellow"))
                return
            player.yellows += 1
            yellows[team_name] += 1
            events.append(Event(minute=minute, team=team_name, kind="yellow_card", player=player.name))
            # occasional straight red
            if self.rng.random() < 0.06 / max(0.7, player.player.discipline):
                player.red = True
                player.on_pitch = False
                if player.minute_on is not None:
                    player.minutes_played += max(0, minute - player.minute_on)
                    player.minute_on = None
                reds[team_name] += 1
                events.append(Event(minute=minute, team=team_name, kind="red_card", player=player.name, detail="Straight red"))

    def _maybe_injury(self, team_name: str, state: dict[str, Any], minute: int, events: list[Event], injuries: dict[str, int], subs_used: dict[str, int], windows_used: dict[str, int]) -> None:
        candidates = self._on_pitch(state)
        if not candidates:
            return
        # injuries more likely when tired / low fitness
        base = 0.0007
        tired = sum(1 for p in candidates if p.fatigue < 0.78)
        prob = base + tired * 0.00025
        if self.rng.random() >= prob:
            return
        weights = [1.2 if p.fatigue < 0.8 else 0.7 for p in candidates]
        player = weighted_choice(candidates, weights, self.rng)
        player.injured_off = True
        injuries[team_name] += 1
        events.append(Event(minute=minute, team=team_name, kind="injury", player=player.name, detail="Injured off"))
        # _make_sub handles minute accounting and removing player from pitch.
        self._make_sub(team_name, state, minute, events, subs_used, windows_used, reason="injury", off=player)
        # If no sub was possible (bench empty/maxed), still remove injured player.
        if player.on_pitch:
            if player.minute_on is not None:
                player.minutes_played += max(0, minute - player.minute_on)
                player.minute_on = None
            player.on_pitch = False

    def _maybe_tactical_sub(self, team_name: str, state: dict[str, Any], minute: int, goals_for: int, goals_against: int, events: list[Event], subs_used: dict[str, int], windows_used: dict[str, int]) -> None:
        if state["subs_made"] >= MAX_SUBS or minute < 55 or minute > 90:
            return
        # Goalkeepers are never taken off tactically, and a lineup made up
        # only of keepers (or with nobody on the pitch at all) has nothing
        # useful to swap.  Checking this before selecting the outgoing player
        # keeps this safe for tiny/incomplete squads.
        candidates = [p for p in self._on_pitch(state) if p.position != "GK"]
        if not candidates:
            return
        tired = [p for p in candidates if p.fatigue < 0.76]
        trailing = goals_for < goals_against
        if not tired and not (trailing and minute >= 65 and self.rng.random() < 0.15):
            return
        # limit substitution frequency
        if self.rng.random() > (0.18 if tired else 0.08):
            return
        off = min(tired or candidates, key=lambda p: (p.fatigue, -p.minutes_played))
        reason = "tactical" if not tired else "fatigue"
        self._make_sub(team_name, state, minute, events, subs_used, windows_used, reason=reason, off=off)

    def _make_sub(self, team_name: str, state: dict[str, Any], minute: int, events: list[Event], subs_used: dict[str, int], windows_used: dict[str, int], reason: str, off: ActivePlayer) -> None:
        if state["subs_made"] >= MAX_SUBS:
            return
        bench = [p for p in state["bench"] if not p.on_pitch and not p.red and not p.injured_off and p.player.available]
        if not bench:
            return
        # prefer same position
        same = [p for p in bench if p.position == off.position]
        pool = same or bench
        pool.sort(key=lambda p: p.availability_score(), reverse=True)
        on = pool[0]
        # credit minutes for the outgoing player
        if off.minute_on is not None:
            off.minutes_played += max(0, minute - off.minute_on)
            off.minute_on = None
        on.on_pitch = True
        on.minute_on = minute
        off.on_pitch = False
        state["bench"] = [p for p in state["bench"] if p.name != on.name]
        state["subs_made"] += 1
        subs_used[team_name] += 1
        if reason != "injury":
            state["sub_windows_used"] = min(SUB_WINDOWS, state["sub_windows_used"] + 1)
            windows_used[team_name] = state["sub_windows_used"]
        events.append(Event(minute=minute, team=team_name, kind="substitution", player=on.name, detail=f"On for {off.name} ({reason})"))

    # ---------------- selection helpers ----------------
    def _pick_player(self, state: dict[str, Any], kind: str) -> ActivePlayer | None:
        players = self._on_pitch(state)
        if not players:
            players = [p for p in state["roster"] if not p.red]
        if not players:
            return None
        if kind == "card":
            weights = []
            for p in players:
                base = 1.4 if p.position == "DF" else 1.0 if p.position == "MF" else 0.7
                weights.append(base / max(0.45, p.player.discipline))
            return weighted_choice(players, weights, self.rng)
        weights = []
        for p in players:
            base = POSITION_SHOT_WEIGHT.get(p.position, 1.0)
            form = 0.75 + 0.25 * max(0.5, min(1.5, p.player.form))
            fatigue = max(0.65, p.fatigue)
            weights.append(base * p.player.finishing * (0.7 + 0.3 * p.player.pace) * form * fatigue)
        return weighted_choice(players, weights, self.rng)

    def _pick_assister(self, state: dict[str, Any], scorer: ActivePlayer | None) -> ActivePlayer | None:
        players = [p for p in self._on_pitch(state) if not scorer or p.name != scorer.name]
        if not players:
            return None
        weights = []
        for p in players:
            base = POSITION_ASSIST_WEIGHT.get(p.position, 1.0)
            weights.append(base * p.player.creativity * (0.7 + 0.3 * p.player.pace) * max(0.65, p.fatigue))
        return weighted_choice(players, weights, self.rng)

    def _player_finishing(self, player: ActivePlayer | None) -> float:
        if not player:
            return 1.0
        return max(0.5, min(1.8, player.player.finishing * (0.8 + 0.2 * player.player.form) * max(0.7, player.fatigue)))

    def _player_creativity(self, player: ActivePlayer | None) -> float:
        if not player:
            return 1.0
        return max(0.5, min(1.8, player.player.creativity * (0.8 + 0.2 * player.player.form) * max(0.7, player.fatigue)))

    def _finalize_minutes(self, state: dict[str, Any], total_minutes: int) -> None:
        for p in state["roster"]:
            if p.on_pitch and p.minute_on is not None:
                p.minutes_played += max(0, total_minutes - p.minute_on)
                p.minute_on = None
            # if they were red-carded/injured off we already credited minutes at sub/off moment (or approximate below)
            if p.minutes_played == 0 and p in state["lineup"] and not p.on_pitch:
                # likely subbed off/red/injured before we tracked; rough fallback
                p.minutes_played = max(1, min(total_minutes - 1, 60))

    def _lineup_summary(self, state: dict[str, Any]) -> list[dict[str, Any]]:
        names = {p.name for p in state["lineup"]}
        out = []
        for p in state["roster"]:
            if p.name in names or p.minutes_played > 0 or p.goals or p.assists or p.yellows or p.red:
                out.append({
                    "name": p.name,
                    "position": p.position,
                    "started": p.name in names,
                    "minutes": p.minutes_played,
                    "goals": p.goals,
                    "assists": p.assists,
                })
        return out

    def _player_stats(self, state: dict[str, Any]) -> list[dict[str, Any]]:
        rows = []
        for p in state["roster"]:
            if p.minutes_played == 0 and not (p.goals or p.assists or p.shots or p.yellows or p.red or p.injured_off):
                continue
            rows.append({
                "name": p.name,
                "position": p.position,
                "minutes": p.minutes_played,
                "goals": p.goals,
                "assists": p.assists,
                "shots": p.shots,
                "shots_on_target": p.shots_on_target,
                "yellow_cards": p.yellows,
                "red_cards": 1 if p.red else 0,
                "injured": p.injured_off,
                "fatigue": round(p.fatigue, 2),
                "rating": round(self._player_match_rating(p), 1),
            })
        rows.sort(key=lambda r: (r["rating"], r["goals"], r["assists"]), reverse=True)
        return rows

    def _player_match_rating(self, p: ActivePlayer) -> float:
        rating = 6.0
        rating += p.goals * 1.2
        rating += p.assists * 0.7
        rating += p.shots_on_target * 0.15
        rating -= p.yellows * 0.3
        rating -= 1.0 if p.red else 0.0
        rating -= 0.3 if p.injured_off else 0.0
        # small bonus for defensive/gk involvement not fully modeled
        if p.position == "GK" and p.minutes_played > 0:
            rating += 0.1
        rating += (p.fatigue - 0.8) * 0.5
        return max(3.0, min(10.0, rating))

    def _man_of_the_match(self, home: str, away: str, home_state: dict[str, Any], away_state: dict[str, Any]) -> dict[str, Any] | None:
        candidates = []
        for team_name, state in ((home, home_state), (away, away_state)):
            for p in state["roster"]:
                if p.minutes_played <= 0 and not p.goals and not p.assists:
                    continue
                candidates.append({
                    "team": team_name,
                    "name": p.name,
                    "position": p.position,
                    "rating": round(self._player_match_rating(p), 1),
                    "goals": p.goals,
                    "assists": p.assists,
                })
        if not candidates:
            return None
        candidates.sort(key=lambda r: (r["rating"], r["goals"], r["assists"]), reverse=True)
        return candidates[0]


def _event_order(kind: str) -> int:
    order = {
        "kickoff": 0,
        "lineup": 1,
        "bench": 2,
        "goal": 3,
        "shot": 4,
        "injury": 5,
        "substitution": 6,
        "yellow_card": 7,
        "red_card": 8,
        "corner": 9,
        "half_time": 10,
        "stoppage_time": 11,
        "full_time": 12,
    }
    return order.get(kind, 99)
