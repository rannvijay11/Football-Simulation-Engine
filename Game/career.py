from __future__ import annotations

import json
import random
import hashlib
from dataclasses import dataclass, field
from datetime import date as _date, timedelta as _timedelta
from pathlib import Path
from typing import Any

from football_sim.config import DEFAULT_BASE_GOALS, DEFAULT_HOME_ADVANTAGE, DEFAULT_RHO
from football_sim.data.models import MatchResult, TableRow, Team
from football_sim.ratings.models import PoissonModel
from football_sim.sim.match import MatchSimulator, MatchForecast
from football_sim.sim.playbyplay import PlayByPlaySimulator
from football_sim.sim.season import SeasonResult
from football_sim.utils.rng import make_rng

from .data import load_world


def _clamp(value: float, low: float, high: float) -> float:
    return max(low, min(high, float(value)))


def _season_start(year: int) -> _date:
    """A stable pre-season start date for day-by-day careers."""
    return _date(int(year), 8, 8)


@dataclass
class TransferOffer:
    """A negotiation thread between the manager and a selling club."""

    id: str
    player: str
    from_club: str
    fee: int
    status: str = "pending"
    counter_fee: int | None = None
    round: int = 1
    history: list[dict[str, Any]] = field(default_factory=list)

    def as_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "player": self.player,
            "from_club": self.from_club,
            "fee": self.fee,
            "status": self.status,
            "counter_fee": self.counter_fee,
            "round": self.round,
            "history": list(self.history),
        }

    @classmethod
    def from_dict(cls, payload: dict[str, Any]) -> "TransferOffer":
        return cls(
            id=str(payload.get("id", "")),
            player=str(payload.get("player", "")),
            from_club=str(payload.get("from_club", "")),
            fee=int(payload.get("fee", 0)),
            status=str(payload.get("status", "pending")),
            counter_fee=payload.get("counter_fee"),
            round=int(payload.get("round", 1) or 1),
            history=list(payload.get("history", [])),
        )


def _default_inbox() -> list[dict[str, Any]]:
    return [
        {
            "from": "Board",
            "subject": "Welcome to the hot seat",
            "body": "The fans want progress, the board wants stability, and the fixtures come fast. Keep the club competitive and build for the future.",
            "read": False,
        }
    ]


@dataclass
class ManagerProfile:
    name: str
    club: str
    nationality: str = "International"
    reputation: int = 50

    def as_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "club": self.club,
            "nationality": self.nationality,
            "reputation": self.reputation,
        }

    @classmethod
    def from_dict(cls, payload: dict[str, Any]) -> "ManagerProfile":
        return cls(
            name=str(payload.get("name", "Manager")),
            club=str(payload.get("club", "")),
            nationality=str(payload.get("nationality", "International")),
            reputation=int(payload.get("reputation", 50)),
        )


@dataclass
class JobOffer:
    club: str
    league_id: str
    league_name: str
    reason: str

    def as_dict(self) -> dict[str, Any]:
        return {
            "club": self.club,
            "league_id": self.league_id,
            "league_name": self.league_name,
            "reason": self.reason,
        }

    @classmethod
    def from_dict(cls, payload: dict[str, Any]) -> "JobOffer":
        return cls(
            club=str(payload.get("club", "")),
            league_id=str(payload.get("league_id", "")),
            league_name=str(payload.get("league_name", "")),
            reason=str(payload.get("reason", "")),
        )


@dataclass
class ManagerCareer:
    """A manager-career wrapper around the simulation Career world."""

    world: Any
    manager: ManagerProfile
    league_names: dict[str, str] = field(default_factory=dict)
    league_logos: dict[str, str | None] = field(default_factory=dict)
    club_logos: dict[str, str | None] = field(default_factory=dict)
    inbox: list[dict[str, Any]] = field(default_factory=_default_inbox)
    job_offers: list[JobOffer] = field(default_factory=list)
    history: list[dict[str, Any]] = field(default_factory=list)
    budget: int = 0
    tactics: dict[str, str] = field(default_factory=lambda: {"formation": "4-3-3", "mentality": "Balanced"})
    transfer_log: list[dict[str, Any]] = field(default_factory=list)
    _applied_tactics_bonus: float = 0.0
    seed: int = 2027
    # --- day-by-day career state -------------------------------------
    day: int = 0
    season_day: int = 0
    date_label: str = ""
    calendar: dict[str, Any] = field(default_factory=dict)
    matches: list[dict[str, Any]] = field(default_factory=list)
    offers: list[TransferOffer] = field(default_factory=list)
    listings: list[dict[str, Any]] = field(default_factory=list)
    loans: list[dict[str, Any]] = field(default_factory=list)
    lineup: list[str] = field(default_factory=list)
    morale: float = 1.0
    actions_today: list[str] = field(default_factory=list)
    academy_manager: str = "Unassigned"
    academy: list[dict[str, Any]] = field(default_factory=list)
    academy_last_intake_day: int = 0
    scouting_region: str = "England"
    scout_reports: list[dict[str, Any]] = field(default_factory=list)
    # Ephemeral caches; rebuilt after load and never written to disk.
    _simulators: dict[str, tuple[Any, Any]] = field(default_factory=dict, repr=False)

    @classmethod
    def create(
        cls,
        *,
        manager_name: str,
        club_name: str,
        countries: list[str] | None = None,
        data_dir: str | Path | None = None,
        seed: int | None = None,
    ) -> "ManagerCareer":
        pack = load_world(countries=countries, data_dir=data_dir)
        world = pack.career
        world.rng = make_rng(seed)
        club = world.teams.get(club_name)
        if club is None:
            # allow case-insensitive selection
            lookup = {name.lower(): name for name in world.teams}
            resolved = lookup.get(club_name.lower())
            if not resolved:
                raise ValueError(f"unknown club: {club_name!r}")
            club_name = resolved
        manager = ManagerProfile(name=manager_name, club=club_name)
        career = cls(
            world=world,
            manager=manager,
            league_names=pack.league_names,
            league_logos=pack.league_logos,
            club_logos=pack.club_logos,
            seed=int(seed or 2027),
        )
        career.budget = max(2_000_000, int((club.elo - 1100) * 250_000))
        career.date_label = _season_start(world.season).isoformat()
        career._refresh_job_offers()
        return career

    @property
    def season(self) -> str:
        return self.world.season_label

    def club_league(self, club_name: str | None = None) -> dict[str, Any] | None:
        club_name = club_name or self.manager.club
        for league in self.world._sorted_leagues():
            if club_name in league.teams:
                return {
                    "id": league.id,
                    "name": self.league_names.get(league.id, league.name),
                    "country": league.country,
                    "level": league.level,
                    "logo": self.league_logos.get(league.id),
                }
        return None

    def club_record(self, club_name: str | None = None) -> dict[str, Any] | None:
        club_name = club_name or self.manager.club
        team = self.world.teams.get(club_name)
        if team is None:
            return None
        league = self.club_league(club_name)
        players = sorted(team.players, key=lambda p: (-(p.overall), p.name))
        return {
            "name": team.name,
            "elo": round(team.elo, 1),
            "personality": self.team_personality(team.name),
            "logo": self.club_logos.get(team.name),
            "league": league,
            "squad_size": len(team.players),
            "squad_coverage": "limited" if len(team.players) < 16 else "complete",
            "avg_overall": round(sum(p.overall for p in team.players) / len(team.players), 3) if team.players else 0.0,
            "top_players": [
                {
                    "name": p.name,
                    "position": p.position,
                    "overall": round(p.overall, 2),
                    "fitness": round(p.fitness, 2),
                    "form": round(p.form, 2),
                    "age": p.age if p.age is not None else self.player_age(p.name),
                    "age_estimated": p.age is None,
                    "personality": self.player_personality(p),
                }
                for p in players[:12]
            ],
        }

    def player_age(self, name: str) -> int:
        player = next(
            (p for team in self.world.teams.values() for p in team.players if p.name == name),
            None,
        )
        if player is not None and player.age is not None:
            return player.age
        digest = hashlib.blake2b(name.encode("utf-8"), digest_size=2).digest()
        return 18 + int.from_bytes(digest, "big") % 19

    def player_personality(self, player: Any) -> str:
        if getattr(player, "personality", ""):
            return player.personality
        profiles = ("Leader", "Professional", "Creative", "Competitive", "Calm", "Unpredictable")
        digest = hashlib.blake2b(player.name.encode("utf-8"), digest_size=2).digest()
        return profiles[int.from_bytes(digest, "big") % len(profiles)]

    def team_personality(self, club_name: str | None = None) -> str:
        name = club_name or self.manager.club
        profiles = ("Front-foot", "Possession-minded", "Counter-attacking", "Organised", "High-pressing")
        digest = hashlib.blake2b(name.encode("utf-8"), digest_size=2).digest()
        return profiles[int.from_bytes(digest, "big") % len(profiles)]

    def player_value(self, player: Any) -> int:
        age = self.player_age(player.name)
        known_value = getattr(player, "market_value", None)
        if known_value is not None and known_value > 0:
            # Player packs quote Transfermarkt values in EUR while the
            # manager UI/finances are displayed in GBP.
            return int(known_value * 0.85)
        base = max(500_000, int((player.overall ** 6) * 12_000_000))
        age_factor = 1.0 if 21 <= age <= 27 else 0.75 if age <= 30 else 0.45 if age <= 33 else 0.2
        return int(base * age_factor)

    def player_wage(self, player: Any) -> int:
        return max(2_000, int(self.player_value(player) / 220))

    def finances(self) -> dict[str, Any]:
        club = self.world.teams[self.manager.club]
        wages = sum(self.player_wage(p) for p in club.players)
        return {
            "transfer_budget": self.budget,
            "weekly_wage_bill": wages,
            "squad_value": sum(self.player_value(p) for p in club.players),
            "squad_size": len(club.players),
        }

    def _squad_average(self) -> float:
        club = self.world.teams[self.manager.club]
        return sum(p.overall for p in club.players) / len(club.players) if club.players else 1.0

    def search_players(
        self,
        *,
        query: str = "",
        position: str = "",
        max_value: int | None = None,
        limit: int = 60,
    ) -> list[dict[str, Any]]:
        needle = query.strip().lower()
        rows: list[dict[str, Any]] = []
        for club_name, team in self.world.teams.items():
            if club_name == self.manager.club:
                continue
            for player in team.players:
                if needle and needle not in player.name.lower():
                    continue
                if position and player.position != position.upper():
                    continue
                value = self.player_value(player)
                if max_value is not None and value > max_value:
                    continue
                rows.append(
                    {
                        "name": player.name,
                        "position": player.position,
                        "overall": round(player.overall, 2),
                        "age": self.player_age(player.name),
                        "age_estimated": player.age is None,
                        "personality": self.player_personality(player),
                        "value": value,
                        "wage": self.player_wage(player),
                        "club": club_name,
                        "club_logo": self.club_logos.get(club_name),
                    }
                )
        rows.sort(key=lambda r: (-r["overall"], r["value"], r["name"]))
        return rows[:limit]

    def sign_player(self, player_name: str, from_club: str, fee: int | None = None) -> dict[str, Any]:
        source = self.world.teams.get(from_club)
        target = self.world.teams[self.manager.club]
        if source is None:
            raise ValueError(f"unknown club: {from_club!r}")
        player = next((p for p in source.players if p.name == player_name), None)
        if player is None:
            raise ValueError(f"{player_name!r} is not at {from_club}")
        if len(target.players) >= 30:
            raise ValueError("squad is full (30 players)")
        value = int(fee if fee is not None else self.player_value(player))
        if value > self.budget:
            raise ValueError(f"not enough budget: {value:,} needed, {self.budget:,} available")
        avg = self._squad_average()
        change = max(-30.0, min(30.0, (player.overall - avg) * 180.0))
        source.players.remove(player)
        target.players.append(player)
        source.elo -= change * 0.6
        target.elo += change
        self.budget -= value
        record = {
            "player": player.name,
            "position": player.position,
            "from": from_club,
            "to": self.manager.club,
            "fee": value,
            "elo_change": round(change, 2),
        }
        self.transfer_log.insert(0, record)
        self._message("Director of Football", f"Signed {player.name}", f"{player.name} joins from {from_club} for {value:,}. Estimated Elo impact: {change:+.1f}.")
        return record

    def sell_player(self, player_name: str, to_club: str | None = None) -> dict[str, Any]:
        club = self.world.teams[self.manager.club]
        if len(club.players) <= 14:
            raise ValueError("cannot sell below a 14-player squad")
        player = next((p for p in club.players if p.name == player_name), None)
        if player is None:
            raise ValueError(f"{player_name!r} is not in your squad")
        if to_club:
            buyer = self.world.teams.get(to_club)
            if buyer is None:
                raise ValueError(f"unknown club: {to_club!r}")
            if buyer.name == self.manager.club:
                raise ValueError("cannot sell to your own club")
            if len(buyer.players) >= 30:
                raise ValueError(f"{buyer.name} squad is full")
        else:
            league = self.club_league(self.manager.club)
            pool = []
            if league:
                league_obj = self.world.leagues.get(league["id"])
                if league_obj:
                    pool = [self.world.teams[name] for name in league_obj.teams if name != self.manager.club and name in self.world.teams]
            pool = [team for team in pool if len(team.players) < 30] or [
                team for team in self.world.teams.values() if team.name != self.manager.club and len(team.players) < 30
            ]
            if not pool:
                raise ValueError("no club has room to sign this player")
            buyer = max(pool, key=lambda team: (team.elo, team.name))
        value = int(self.player_value(player) * 0.9)
        listing = next((row for row in self.listings if row.get("player") == player_name and row.get("club") == self.manager.club), None)
        if listing and listing.get("type") == "transfer":
            value = max(value, int(listing.get("asking_price", 0)))
        avg = self._squad_average()
        change = max(-30.0, min(0.0, -(player.overall - avg) * 180.0))
        club.players.remove(player)
        club.elo += change
        buyer.players.append(player)
        self.budget += value
        self.listings = [row for row in self.listings if not (row.get("player") == player_name and row.get("club") == self.manager.club)]
        record = {
            "player": player.name,
            "position": player.position,
            "from": self.manager.club,
            "to": buyer.name,
            "fee": value,
            "elo_change": round(change, 2),
        }
        self.transfer_log.insert(0, record)
        self._message("Director of Football", f"Sold {player.name}", f"{player.name} leaves for {buyer.name} ({value:,}). Estimated Elo impact: {change:+.1f}.")
        return record

    def set_tactics(self, formation: str, mentality: str) -> dict[str, Any]:
        self.tactics = {"formation": formation, "mentality": mentality}
        self._message("Assistant Manager", "Tactics updated", f"Now playing {formation} with a {mentality.lower()} approach.")
        return dict(self.tactics)

    def _tactics_bonus(self) -> float:
        mentality = self.tactics.get("mentality", "Balanced")
        formation = self.tactics.get("formation", "4-3-3")
        bonus = {"Attacking": 10.0, "Positive": 5.0, "Balanced": 0.0, "Cautious": -4.0, "Defensive": -8.0}.get(mentality, 0.0)
        bonus += {"4-3-3": 2.0, "4-2-3-1": 1.0, "3-5-2": 0.0, "4-4-2": -1.0, "5-3-2": -2.0}.get(formation, 0.0)
        return bonus

    def squad(self, club_name: str | None = None) -> dict[str, Any]:
        club_name = club_name or self.manager.club
        team = self.world.teams.get(club_name)
        if team is None:
            raise ValueError(f"unknown club: {club_name!r}")
        loaned_out = {row.get("player") for row in self.loans if row.get("from_club") == club_name}
        loaned_in = {row.get("player"): row.get("from_club") for row in self.loans if row.get("to_club") == club_name}
        players = []
        for player in sorted(team.players, key=lambda p: (p.position, -p.overall, p.name)):
            players.append(
                {
                    "name": player.name,
                    "position": player.position,
                    "on_loan": player.name in loaned_out,
                    "loan_from": loaned_in.get(player.name),
                    "age": self.player_age(player.name),
                    "age_estimated": player.age is None,
                    "personality": self.player_personality(player),
                    "overall": round(player.overall, 2),
                    "value": self.player_value(player),
                    "wage": self.player_wage(player),
                    "finishing": round(player.finishing, 2),
                    "creativity": round(player.creativity, 2),
                    "defense": round(player.defense, 2),
                    "pace": round(player.pace, 2),
                    "stamina": round(player.stamina, 2),
                    "discipline": round(player.discipline, 2),
                    "goalkeeping": round(player.goalkeeping, 2),
                    "form": round(player.form, 2),
                    "fitness": round(player.fitness, 2),
                    "injured": bool(player.injured),
                }
            )
        return {
            "club": club_name,
            "league": self.club_league(club_name),
            "logo": self.club_logos.get(club_name),
            "personality": self.team_personality(club_name),
            "squad_coverage": "limited" if len(team.players) < 16 else "complete",
            "players": players,
            "average_overall": round(sum(p.overall for p in team.players) / len(team.players), 2) if team.players else 0.0,
            "average_age": round(sum(self.player_age(p.name) for p in team.players) / len(team.players), 1) if team.players else 0.0,
        }

    def current_table(self) -> list[dict[str, Any]]:
        league = self.club_league(self.manager.club)
        if not league:
            return []
        live = self.calendar.get(league["id"])
        if live and any(row.get("played") for row in live["fixtures"]):
            rows = sorted(
                live["table"].values(),
                key=lambda row: (-int(row["points"]), -int(row["goal_difference"]), -int(row["goals_for"]), str(row["team"])),
            )
            return [{**row, "position": index, "projected": False} for index, row in enumerate(rows, start=1)]
        for season in reversed(self.world.history):
            for row in season.get("leagues", []):
                if row.get("league_id") == league["id"]:
                    table = []
                    for index, entry in enumerate(row.get("table", []), start=1):
                        table.append({**entry, "position": index})
                    return table
        # Pre-season projection: rank by Elo with zeroed records.
        league_obj = self.world.leagues.get(league["id"])
        if league_obj is None:
            return []
        teams = sorted((self.world.teams[name] for name in league_obj.teams), key=lambda t: -t.elo)
        return [
            {
                "team": team.name,
                "position": index,
                "played": 0,
                "won": 0,
                "drawn": 0,
                "lost": 0,
                "goals_for": 0,
                "goals_against": 0,
                "goal_difference": 0,
                "points": 0,
                "form": "",
                "projected": True,
            }
            for index, team in enumerate(teams, start=1)
        ]

    def fixtures(self) -> list[dict[str, Any]]:
        import random

        from football_sim.fixtures import generate_fixtures

        league = self.club_league(self.manager.club)
        if not league:
            return []
        # Once day-by-day mode has started, fixtures carry dates and results.
        live = self.calendar.get(league["id"])
        if live:
            return [
                {
                    "home": row["home"],
                    "away": row["away"],
                    "matchday": row["matchday"],
                    "date": row.get("date"),
                    "played": bool(row.get("played")),
                    "home_goals": row.get("home_goals"),
                    "away_goals": row.get("away_goals"),
                }
                for row in live["fixtures"]
            ]
        league_obj = self.world.leagues.get(league["id"])
        if league_obj is None:
            return []
        teams = list(league_obj.teams)
        random.Random(f"{league['id']}:{self.season}").shuffle(teams)
        fixtures = generate_fixtures(teams, double=True)
        return [
            {"home": f.home, "away": f.away, "matchday": f.matchday}
            for f in fixtures
        ]

    # ------------------------------------------------------------------
    # Day-by-day calendar
    # ------------------------------------------------------------------
    @property
    def current_date(self) -> _date:
        if self.date_label:
            try:
                return _date.fromisoformat(self.date_label)
            except ValueError:
                pass
        return _season_start(self.world.season)

    def _ensure_calendar(self) -> None:
        """Build a dated, round-robin calendar for every live league."""
        if self.calendar:
            return
        from football_sim.fixtures import generate_fixtures

        start = _season_start(self.world.season)
        if not self.date_label:
            self.date_label = start.isoformat()
        self.calendar = {}
        for league in self.world._sorted_leagues():
            teams = [name for name in league.teams if name in self.world.teams]
            if len(teams) < 2:
                continue
            random.Random(f"{league.id}:{self.season}").shuffle(teams)
            fixtures = generate_fixtures(teams, double=True)
            rows = []
            for fixture in fixtures:
                played_on = start + _timedelta(days=7 * (fixture.matchday - 1))
                rows.append(
                    {
                        "home": fixture.home,
                        "away": fixture.away,
                        "matchday": fixture.matchday,
                        "date": played_on.isoformat(),
                        "played": False,
                        "home_goals": None,
                        "away_goals": None,
                    }
                )
            self.calendar[league.id] = {
                "id": league.id,
                "name": self.league_names.get(league.id, league.name),
                "teams": list(teams),
                "fixtures": rows,
                "table": {
                    name: {
                        "team": name,
                        "played": 0,
                        "won": 0,
                        "drawn": 0,
                        "lost": 0,
                        "goals_for": 0,
                        "goals_against": 0,
                        "goal_difference": 0,
                        "points": 0,
                        "form": "",
                    }
                    for name in teams
                },
                "complete": False,
            }
        self._simulators.clear()

    def _simulator_for(self, league_id: str) -> tuple[Any, Any]:
        cached = self._simulators.get(league_id)
        if cached is not None:
            return cached
        model, _ = self._manager_model(league_id)
        sim = MatchSimulator(model, rng=self.world.rng)
        self._simulators[league_id] = (model, sim)
        return model, sim

    def _match_modifiers(self) -> tuple[float, float]:
        """Attack/defence multipliers from tactics, lineup quality and morale."""
        mentality = self.tactics.get("mentality", "Balanced")
        formation = self.tactics.get("formation", "4-3-3")
        attack = {
            "Attacking": 1.12,
            "Positive": 1.06,
            "Balanced": 1.0,
            "Cautious": 0.94,
            "Defensive": 0.88,
        }.get(mentality, 1.0)
        shape = {
            "4-3-3": (1.04, 1.03),
            "4-2-3-1": (1.0, 1.0),
            "3-5-2": (1.03, 1.04),
            "4-4-2": (0.97, 1.01),
            "5-3-2": (0.92, 0.94),
        }.get(formation, (1.0, 1.0))
        morale = _clamp(self.morale, 0.8, 1.2)
        atk = attack * shape[0] * morale
        # Higher values are a *weaker* defence in the team model.
        weakness = (1.0 + (attack - 1.0) * 0.7) * shape[1] / morale
        club = self.world.teams[self.manager.club]
        if self.lineup and club.players:
            chosen = [p for p in club.players if p.name in set(self.lineup)]
            if chosen:
                selected = sum(p.overall for p in chosen) / len(chosen)
                whole = sum(p.overall for p in club.players) / len(club.players)
                if whole > 0:
                    quality = _clamp(selected / whole, 0.85, 1.15)
                    atk *= quality
                    weakness /= quality
        return atk, max(0.55, weakness)

    def _team_style_modifiers(self, club_name: str) -> tuple[float, float]:
        return {
            "Front-foot": (1.035, 1.025),
            "Possession-minded": (1.02, 0.98),
            "Counter-attacking": (1.025, 1.015),
            "Organised": (0.985, 0.94),
            "High-pressing": (1.03, 1.05),
        }[self.team_personality(club_name)]

    def _manager_model(self, league_id: str) -> tuple[PoissonModel, dict[str, Team]]:
        """Build model teams for one league, with manager tactics applied."""
        league = self.world.leagues[league_id]
        derived = {team.name: team for team in self.world._league_teams(league)}
        teams: dict[str, Team] = {}
        for name in league.teams:
            source = self.world.teams.get(name)
            base = derived.get(name)
            if source is None or base is None:
                continue
            style_attack, style_defense = self._team_style_modifiers(name)
            attack, defense = base.attack * style_attack, base.defense * style_defense
            if name == self.manager.club:
                atk_mult, def_mult = self._match_modifiers()
                attack *= atk_mult
                defense *= def_mult
            teams[name] = Team(
                name=name,
                attack=attack,
                defense=defense,
                elo=source.elo,
                players=list(source.players),
            )
        model = PoissonModel(
            teams,
            base_goals=DEFAULT_BASE_GOALS,
            home_advantage=DEFAULT_HOME_ADVANTAGE,
            rho=DEFAULT_RHO,
        )
        return model, teams

    def _apply_match_progression(self, result: MatchResult, teams: dict[str, Team]) -> None:
        """Carry minutes, form, fitness and injuries back into the squads."""
        for name in (result.home, result.away):
            team = teams.get(name)
            if team is None:
                continue
            rows = {row.get("name"): row for row in (result.stats or {}).get("players", {}).get(name, [])}
            for player in team.players:
                row = rows.get(player.name)
                if not row:
                    continue
                minutes = int(row.get("minutes", 0) or 0)
                player.minutes += minutes
                goals = int(row.get("goals", 0) or 0)
                assists = int(row.get("assists", 0) or 0)
                rating = float(row.get("rating", 6.5) or 6.5)
                form_delta = 0.025 * goals + 0.012 * assists + 0.015 * (rating - 6.8)
                if row.get("yellow_cards"):
                    form_delta -= 0.01 * int(row["yellow_cards"])
                if row.get("red_cards"):
                    form_delta -= 0.06
                player.form = _clamp(player.form + form_delta, 0.5, 1.5)
                player.fitness = _clamp(player.fitness - minutes / 90.0 * 0.09 + 0.02, 0.5, 1.2)
                if row.get("injured"):
                    player.injured = True
                    player.fitness = min(player.fitness, 0.65)

    @staticmethod
    def _record_table_result(
        table: dict[str, dict[str, Any]], home: str, away: str, hg: int, ag: int
    ) -> None:
        for name, gf, ga, outcome in (
            (home, hg, ag, "W" if hg > ag else "D" if hg == ag else "L"),
            (away, ag, hg, "W" if ag > hg else "D" if ag == hg else "L"),
        ):
            row = table.get(name)
            if row is None:
                continue
            row["played"] += 1
            row["goals_for"] += gf
            row["goals_against"] += ga
            row["goal_difference"] = row["goals_for"] - row["goals_against"]
            if outcome == "W":
                row["won"] += 1
                row["points"] += 3
            elif outcome == "D":
                row["drawn"] += 1
                row["points"] += 1
            else:
                row["lost"] += 1
            row["form"] = (str(row.get("form", "")) + outcome)[-5:]

    def _store_match(self, result: MatchResult, league: dict[str, Any], fixture: dict[str, Any]) -> dict[str, Any]:
        club = self.manager.club
        entry = {
            "id": f"{self.world.season}-{league['id']}-{fixture['matchday']}-{fixture['home']}-{fixture['away']}",
            "season": self.season,
            "league": league["name"],
            "league_id": league["id"],
            "date": fixture["date"],
            "matchday": fixture["matchday"],
            "home": result.home,
            "away": result.away,
            "home_goals": result.home_goals,
            "away_goals": result.away_goals,
            "score": f"{result.home_goals}-{result.away_goals}",
            "home_logo": self.club_logos.get(result.home),
            "away_logo": self.club_logos.get(result.away),
            "events": [
                {
                    "minute": event.minute,
                    "team": event.team,
                    "kind": event.kind,
                    "player": event.player,
                    "detail": event.detail,
                    "xg": event.xg,
                    "play_id": event.play_id,
                }
                for event in result.events
            ],
            "stats": dict(result.stats or {}),
            "lineup": (result.stats or {}).get("lineups", {}).get(club, []),
            "man_of_the_match": (result.stats or {}).get("man_of_the_match"),
        }
        self.matches.insert(0, entry)
        del self.matches[20:]
        return entry

    def _daily_recovery(self) -> None:
        club = self.world.teams[self.manager.club]
        for player in club.players:
            if player.injured:
                player.fitness = min(1.0, player.fitness + 0.08)
                if player.fitness >= 0.92:
                    player.injured = False
            else:
                player.fitness = min(1.0, player.fitness + 0.05)
            player.form = _clamp(player.form + (1.0 - player.form) * 0.08, 0.5, 1.5)
        self.morale = _clamp(self.morale + (1.0 - self.morale) * 0.05, 0.8, 1.2)

    def _process_loan_returns(self) -> None:
        remaining: list[dict[str, Any]] = []
        for loan in self.loans:
            if int(loan.get("until_day", 0)) > self.day:
                remaining.append(loan)
                continue
            name = str(loan.get("player", ""))
            owner = self.world.teams.get(str(loan.get("from_club", "")))
            borrower = self.world.teams.get(str(loan.get("to_club", "")))
            current = next((t for t in (owner, borrower) if t and any(p.name == name for p in t.players)), None)
            if owner is not None and current is not None:
                player = next((p for p in current.players if p.name == name), None)
                if player is not None:
                    current.players.remove(player)
                    if len(owner.players) < 30:
                        owner.players.append(player)
            self._message("Loan Desk", f"{name} back from loan", f"{name} has returned to {loan.get('from_club')} after {loan.get('weeks', 0)} weeks.")
        self.loans = remaining

    def _academy_intake(self) -> dict[str, Any] | None:
        """Create two fictional youth prospects every 28 career days."""
        if self.day - self.academy_last_intake_day < 28:
            return None
        self.academy_last_intake_day = self.day
        first_names = ("Alex", "Sam", "Jordan", "Charlie", "Riley", "Casey", "Jamie", "Taylor")
        surnames = ("Morgan", "Bennett", "Okafor", "Petrov", "Silva", "Khan", "Reed", "Novak")
        positions = ("GK", "DF", "MF", "FW")
        existing = {row["name"] for row in self.academy}
        prospects = []
        for _ in range(2):
            for attempt in range(50):
                name = f"{self.world.rng.choice(first_names)} {self.world.rng.choice(surnames)}"
                if name not in existing:
                    existing.add(name)
                    break
            position = self.world.rng.choice(positions)
            base = self.world.rng.uniform(0.78, 1.08)
            player = {
                "name": name,
                "position": position,
                "age": self.world.rng.randint(15, 18),
                "potential": round(self.world.rng.uniform(1.05, 1.35), 2),
                "overall": round(base, 2),
                "personality": self.world.rng.choice(
                    ("Leader", "Professional", "Creative", "Competitive", "Calm", "Unpredictable")
                ),
                "created_day": self.day,
            }
            self.academy.append(player)
            prospects.append(player)
        self._message("Academy Manager", "Youth intake", f"{len(prospects)} prospects joined the academy: " + ", ".join(p["name"] for p in prospects))
        return {"day": self.day, "prospects": prospects}

    def academy_view(self) -> dict[str, Any]:
        return {
            "manager": self.academy_manager,
            "intake_in_days": max(0, 28 - (self.day - self.academy_last_intake_day)),
            "prospects": list(self.academy),
        }

    def appoint_academy_manager(self, name: str) -> dict[str, Any]:
        name = str(name).strip()
        if not name:
            raise ValueError("academy manager name cannot be empty")
        self.academy_manager = name[:80]
        self._message("Board", "Academy manager appointed", f"{self.academy_manager} is now responsible for youth development.")
        return {"manager": self.academy_manager}

    def promote_prospect(self, name: str) -> dict[str, Any]:
        prospect = next((row for row in self.academy if row["name"] == name), None)
        if prospect is None:
            raise ValueError("academy prospect not found")
        club = self.world.teams[self.manager.club]
        if len(club.players) >= 30:
            raise ValueError("squad is full (30 players)")
        from football_sim.data.models import Player

        overall = float(prospect["overall"])
        player = Player(
            name=prospect["name"],
            position=prospect["position"],
            finishing=overall * self.world.rng.uniform(0.88, 1.14),
            creativity=overall * self.world.rng.uniform(0.88, 1.14),
            defense=overall * self.world.rng.uniform(0.88, 1.14),
            pace=overall * self.world.rng.uniform(0.88, 1.14),
            stamina=overall * self.world.rng.uniform(0.88, 1.14),
            discipline=overall * self.world.rng.uniform(0.88, 1.14),
            goalkeeping=overall * self.world.rng.uniform(0.88, 1.14),
            age=int(prospect["age"]),
            personality=str(prospect["personality"]),
        )
        club.players.append(player)
        self.academy.remove(prospect)
        self._message("Academy Manager", f"{player.name} promoted", f"{player.name} has been added to the first-team squad.")
        return {"name": player.name, "position": player.position, "age": player.age}

    def set_scouting_region(self, region: str) -> dict[str, Any]:
        region = str(region).strip()
        countries = {league.country for league in self.world.leagues.values()}
        if region not in countries:
            raise ValueError("unknown scouting region")
        self.scouting_region = region
        self._message("Chief Scout", "Scouting network reassigned", f"The network is now focused on {region}.")
        return {"region": region}

    def scouting_view(self, region: str | None = None, limit: int = 20) -> dict[str, Any]:
        country = str(region or self.scouting_region)
        league_ids = {league.id for league in self.world.leagues.values() if league.country == country}
        clubs = {name for lid in league_ids for name in self.world.leagues[lid].teams}
        rows = []
        for club_name in clubs:
            if club_name == self.manager.club:
                continue
            for player in self.world.teams[club_name].players:
                rows.append({
                    "name": player.name,
                    "club": club_name,
                    "club_logo": self.club_logos.get(club_name),
                    "position": player.position,
                    "age": self.player_age(player.name),
                    "age_estimated": player.age is None,
                    "overall": round(player.overall, 2),
                    "value": self.player_value(player),
                    "personality": self.player_personality(player),
                })
        rows.sort(key=lambda row: (-row["overall"], row["value"], row["name"]))
        report = {
            "region": country,
            "day": self.day,
            "players_scanned": len(rows),
            "shortlist": rows[:max(1, min(100, int(limit)))],
        }
        self.scout_reports.insert(0, report)
        del self.scout_reports[10:]
        return report

    def club_view(self, club_name: str) -> dict[str, Any]:
        lookup = {name.lower(): name for name in self.world.teams}
        resolved = lookup.get(str(club_name).lower())
        if not resolved:
            raise ValueError(f"unknown club: {club_name!r}")
        record = self.club_record(resolved)
        league = self.club_league(resolved)
        table = []
        if league and league["id"] in self.calendar:
            table = sorted(
                self.calendar[league["id"]]["table"].values(),
                key=lambda row: (-row["points"], -row["goal_difference"], -row["goals_for"], row["team"]),
            )
        return {
            **(record or {}),
            "personality": self.team_personality(resolved),
            "players": self.squad(resolved)["players"],
            "table": table,
            "fixtures": [
                row for row in self.calendar.get(league["id"], {}).get("fixtures", [])
                if resolved in (row["home"], row["away"])
            ][:12] if league else [],
        }

    def advance_day(self) -> dict[str, Any]:
        """Progress the world by one calendar day and play that day's games."""
        self._ensure_calendar()
        self.day += 1
        self.season_day += 1
        self.date_label = (_season_start(self.world.season) + _timedelta(days=self.season_day - 1)).isoformat()
        self.actions_today = []
        self._process_loan_returns()
        academy_intake = self._academy_intake()
        played: list[dict[str, Any]] = []
        mine: list[dict[str, Any]] = []

        for league_id, league in self.calendar.items():
            if league["complete"]:
                continue
            due = [
                row
                for row in league["fixtures"]
                if not row["played"] and str(row["date"]) <= self.date_label
            ]
            if not due:
                continue
            model, simulator = self._simulator_for(league_id)
            for fixture in due:
                is_mine = self.manager.club in (fixture["home"], fixture["away"])
                if is_mine:
                    manager_model, teams = self._manager_model(league_id)
                    engine = PlayByPlaySimulator(manager_model, teams, rng=self.world.rng)
                    result = engine.simulate(
                        fixture["home"],
                        fixture["away"],
                        preferred_lineups={self.manager.club: list(self.lineup)} if self.lineup else None,
                    )
                    self._apply_match_progression(result, teams)
                    self._store_match(result, league, fixture)
                else:
                    hg, ag = simulator.sample_score(fixture["home"], fixture["away"])
                    result = MatchResult(home=fixture["home"], away=fixture["away"], home_goals=hg, away_goals=ag)
                fixture["played"] = True
                fixture["home_goals"] = result.home_goals
                fixture["away_goals"] = result.away_goals
                self._record_table_result(league["table"], fixture["home"], fixture["away"], result.home_goals, result.away_goals)
                summary = {
                    "league": league["name"],
                    "matchday": fixture["matchday"],
                    "home": fixture["home"],
                    "away": fixture["away"],
                    "home_goals": result.home_goals,
                    "away_goals": result.away_goals,
                    "score": f"{result.home_goals}-{result.away_goals}",
                    "home_logo": self.club_logos.get(fixture["home"]),
                    "away_logo": self.club_logos.get(fixture["away"]),
                    "mine": is_mine,
                }
                played.append(summary)
                if is_mine:
                    mine.append(summary)
            if all(row["played"] for row in league["fixtures"]):
                league["complete"] = True

        if not played:
            self._daily_recovery()

        played_date = self.date_label
        season_summary = None
        if self.calendar and all(league["complete"] for league in self.calendar.values()):
            season_summary = self._finish_day_season()

        self._refresh_job_offers()
        return {
            "day": self.day,
            "date": played_date,
            "weekday": _date.fromisoformat(played_date).strftime("%A"),
            "matches": played[:80],
            "my_matches": mine,
            "season_complete": season_summary is not None,
            "summary": season_summary,
            "season": self.season,
            "academy_intake": academy_intake,
        }

    def _finish_day_season(self) -> dict[str, Any]:
        """Close a day-by-day season using the live tables and results."""
        for team in self.world.teams.values():
            for player in team.players:
                if player.age is not None:
                    player.age = min(55, player.age + 1)
        for prospect in self.academy:
            prospect["age"] = min(21, int(prospect.get("age", 16)) + 1)
        results: dict[str, SeasonResult] = {}
        summaries: list[dict[str, Any]] = []
        for league_id, state in self.calendar.items():
            rows = sorted(
                state["table"].values(),
                key=lambda row: (-int(row["points"]), -int(row["goal_difference"]), -int(row["goals_for"]), str(row["team"])),
            )
            table = [
                TableRow(
                    team=str(row["team"]),
                    played=int(row["played"]),
                    won=int(row["won"]),
                    drawn=int(row["drawn"]),
                    lost=int(row["lost"]),
                    goals_for=int(row["goals_for"]),
                    goals_against=int(row["goals_against"]),
                    points=int(row["points"]),
                    form=list(str(row.get("form", ""))),
                )
                for row in rows
            ]
            match_results = [
                MatchResult(
                    home=row["home"],
                    away=row["away"],
                    home_goals=int(row["home_goals"]),
                    away_goals=int(row["away_goals"]),
                )
                for row in state["fixtures"]
                if row["played"]
            ]
            results[league_id] = SeasonResult(table=table, results=match_results, fixtures=[], teams=[])
            summaries.append(
                {
                    "league_id": league_id,
                    "name": state["name"],
                    "country": "",
                    "level": 1,
                    "champion": table[0].team if table else "",
                    "table": [row.as_dict() for row in table],
                }
            )
        self.world._update_elo(results)
        moves = self.world._promotion_moves(results)
        self.world._apply_moves(moves)
        self.world._validate()
        transfers = self.world._simulate_transfers(self.season, activity=0.10)
        record = {
            "season": self.season,
            "year": self.world.season,
            "leagues": summaries,
            "promotions": [move.as_dict() for move in moves],
            "transfers": transfers,
        }
        self.world.history.append(record)
        self.world.season += 1
        summary = self._season_report(record)
        self.history.append(summary)
        self.calendar = {}
        self._simulators.clear()
        self.season_day = 0
        self.date_label = _season_start(self.world.season).isoformat()
        return summary

    # ------------------------------------------------------------------
    # Daily actions and tactics
    # ------------------------------------------------------------------
    def daily_action(self, kind: str, focus: str = "") -> dict[str, Any]:
        kind = str(kind).lower()
        if self.actions_today:
            raise ValueError(f"already used {self.actions_today[0]} today; one action per day")
        club = self.world.teams[self.manager.club]
        detail = ""
        if kind == "training":
            focus = str(focus or "fitness").lower()
            if focus not in {"fitness", "attacking", "defending", "keeper"}:
                raise ValueError("unknown training focus")
            for player in club.players:
                if focus == "attacking":
                    player.finishing = _clamp(player.finishing + 0.018, 0.5, 1.8)
                    player.creativity = _clamp(player.creativity + 0.015, 0.5, 1.8)
                elif focus == "defending":
                    player.defense = _clamp(player.defense + 0.02, 0.5, 1.8)
                elif focus == "keeper" and player.position == "GK":
                    player.goalkeeping = _clamp(player.goalkeeping + 0.025, 0.5, 1.8)
                else:
                    player.stamina = _clamp(player.stamina + 0.02, 0.5, 1.8)
                    player.pace = _clamp(player.pace + 0.008, 0.5, 1.8)
                player.fitness = min(1.0, player.fitness + 0.02)
            detail = f"{focus.capitalize()} session completed."
        elif kind == "brief":
            self.morale = _clamp(self.morale + 0.06, 0.8, 1.2)
            for player in club.players:
                player.form = _clamp(player.form + 0.008, 0.5, 1.5)
            detail = "Team brief lifted morale."
        elif kind == "rest":
            for player in club.players:
                player.fitness = min(1.0, player.fitness + 0.10)
                if player.injured and player.fitness >= 0.92:
                    player.injured = False
            self.morale = _clamp(self.morale + 0.01, 0.8, 1.2)
            detail = "Recovery session: fitness boosted."
        elif kind == "scout":
            targets = self.search_players(limit=3)
            detail = "Scouts: " + (", ".join(f"{t['name']} ({t['club']})" for t in targets) or "no new leads")
        else:
            raise ValueError("unknown daily action")
        self.actions_today.append(kind)
        self._message("Staff", f"Daily action: {kind}", detail)
        return {"date": self.date_label, "action": kind, "focus": focus, "detail": detail, "morale": round(self.morale, 3)}

    def set_lineup(self, players: list[str]) -> dict[str, Any]:
        club = self.world.teams[self.manager.club]
        available = {player.name for player in club.players}
        chosen: list[str] = []
        for name in players:
            name = str(name)
            if name in available and name not in chosen:
                chosen.append(name)
        if chosen and len(chosen) > 11:
            raise ValueError("a starting XI can have at most 11 players")
        self.lineup = chosen
        self._message("Assistant Manager", "Starting XI updated", "Selected: " + (", ".join(chosen) if chosen else "automatic best XI"))
        return {"lineup": list(self.lineup)}

    def forecast(self) -> dict[str, Any] | None:
        """Preview the next manager fixture with current tactics applied."""
        self._ensure_calendar()
        league = self.club_league(self.manager.club)
        if not league:
            return None
        state = self.calendar.get(league["id"])
        if not state:
            return None
        fixture = next(
            (row for row in state["fixtures"] if not row["played"] and self.manager.club in (row["home"], row["away"])),
            None,
        )
        if fixture is None:
            return None
        model, _ = self._manager_model(league["id"])
        forecast: MatchForecast = MatchSimulator(model, rng=self.world.rng).forecast(fixture["home"], fixture["away"])
        atk, weakness = self._match_modifiers()
        return {
            **forecast.as_dict(),
            "date": fixture["date"],
            "matchday": fixture["matchday"],
            "tactics": dict(self.tactics),
            "lineup": list(self.lineup),
            "attack_multiplier": round(atk, 3),
            "defence_weakness_multiplier": round(weakness, 3),
            "morale": round(self.morale, 3),
        }

    def day_view(self) -> dict[str, Any]:
        self._ensure_calendar()
        league = self.club_league(self.manager.club)
        state = self.calendar.get(league["id"]) if league else None
        next_fixture = None
        if state:
            next_fixture = next(
                (row for row in state["fixtures"] if not row["played"] and self.manager.club in (row["home"], row["away"])),
                None,
            )
        return {
            "day": self.day,
            "date": self.date_label,
            "weekday": self.current_date.strftime("%A"),
            "morale": round(self.morale, 3),
            "actions_today": list(self.actions_today),
            "action_limit": 1,
            "next_match": next_fixture,
            "recent_matches": self.matches[:8],
            "forecast": self.forecast(),
        }

    # ------------------------------------------------------------------
    # Transfers, negotiations, listings and loans
    # ------------------------------------------------------------------
    def request_transfer(self, player_name: str, from_club: str, fee: int) -> dict[str, Any]:
        source = self.world.teams.get(from_club)
        if source is None:
            raise ValueError(f"unknown club: {from_club!r}")
        if from_club == self.manager.club:
            raise ValueError("that player is already at your club")
        player = next((p for p in source.players if p.name == player_name), None)
        if player is None:
            raise ValueError(f"{player_name!r} is not at {from_club}")
        fee = max(0, int(fee))
        value = self.player_value(player)
        listing = next((row for row in self.listings if row.get("player") == player_name and row.get("club") == from_club), None)
        asking = int(listing["asking_price"]) if listing else value
        if fee >= asking * 1.05:
            record = self.sign_player(player_name, from_club, fee=fee)
            self._message("Transfer Desk", f"Bid accepted for {player_name}", f"{from_club} accepted {fee:,} immediately.")
            return {"status": "accepted", "record": record, "fee": fee}
        offer = TransferOffer(
            id=f"offer-{self.day}-{len(self.offers) + 1}-{player_name}".replace(" ", "-"),
            player=player_name,
            from_club=from_club,
            fee=fee,
            status="pending",
            history=[{"round": 1, "fee": fee, "from": "You", "text": f"Opening bid of {fee:,} submitted."}],
        )
        if fee >= asking * 0.85:
            counter = max(fee + 1, int(asking * (1.0 if listing else 1.08)))
            offer.status = "countered"
            offer.counter_fee = counter
            offer.history.append({"round": 1, "fee": counter, "from": from_club, "text": f"{from_club} want {counter:,}."})
            self._message("Transfer Desk", f"Counter offer for {player_name}", f"{from_club} rejected {fee:,} and asked for {counter:,}.")
        else:
            offer.status = "rejected"
            offer.history.append({"round": 1, "fee": 0, "from": from_club, "text": f"{from_club} consider {fee:,} too low and ask for at least {asking:,}."})
            self._message("Transfer Desk", f"Bid rejected for {player_name}", f"{from_club} want at least {asking:,}.")
        self.offers.insert(0, offer)
        del self.offers[20:]
        return offer.as_dict()

    def respond_offer(self, offer_id: str, action: str, fee: int | None = None) -> dict[str, Any]:
        offer = next((item for item in self.offers if item.id == offer_id), None)
        if offer is None:
            raise ValueError("unknown transfer offer")
        action = str(action).lower()
        if action == "withdraw":
            offer.status = "withdrawn"
            offer.history.append({"round": offer.round, "fee": 0, "from": "You", "text": "Bid withdrawn."})
            return offer.as_dict()
        if offer.status in {"accepted", "withdrawn"}:
            raise ValueError(f"offer is already {offer.status}")
        if action == "accept_counter":
            if offer.status != "countered" or offer.counter_fee is None:
                raise ValueError("there is no counter offer to accept")
            amount = int(offer.counter_fee)
        elif action == "increase":
            amount = int(fee or 0)
            if amount <= offer.fee:
                raise ValueError("new bid must be higher than the previous bid")
            source = self.world.teams[offer.from_club]
            player = next((p for p in source.players if p.name == offer.player), None)
            if player is None:
                raise ValueError(f"{offer.player!r} is no longer at {offer.from_club}")
            asking = self.player_value(player)
            listing = next((row for row in self.listings if row.get("player") == offer.player and row.get("club") == offer.from_club), None)
            if listing:
                asking = int(listing["asking_price"])
            if amount >= asking * 0.95:
                offer.history.append({"round": offer.round + 1, "fee": amount, "from": "You", "text": f"Improved bid of {amount:,}."})
                record = self.sign_player(offer.player, offer.from_club, fee=amount)
                offer.status = "accepted"
                offer.fee = amount
                return {"status": "accepted", "record": record, "offer": offer.as_dict()}
            offer.status = "countered"
            offer.fee = amount
            offer.round += 1
            offer.counter_fee = int(asking * 1.02)
            offer.history.append({"round": offer.round, "fee": amount, "from": "You", "text": f"Improved bid of {amount:,}."})
            offer.history.append({"round": offer.round, "fee": offer.counter_fee, "from": offer.from_club, "text": f"Still short: {offer.counter_fee:,}."})
            return offer.as_dict()
        else:
            raise ValueError("unknown negotiation action")
        record = self.sign_player(offer.player, offer.from_club, fee=amount)
        offer.status = "accepted"
        offer.fee = amount
        offer.history.append({"round": offer.round + 1, "fee": amount, "from": "You", "text": f"Accepted {amount:,}."})
        self._message("Transfer Desk", f"Deal agreed for {offer.player}", f"{offer.from_club} accepted {amount:,}.")
        return {"status": "accepted", "record": record, "offer": offer.as_dict()}

    def list_player(self, player_name: str, listing_type: str = "transfer", asking_price: int | None = None) -> dict[str, Any]:
        listing_type = str(listing_type).lower()
        if listing_type not in {"transfer", "loan"}:
            raise ValueError("listing type must be transfer or loan")
        club = self.world.teams[self.manager.club]
        player = next((p for p in club.players if p.name == player_name), None)
        if player is None:
            raise ValueError(f"{player_name!r} is not in your squad")
        price = int(asking_price if asking_price is not None else self.player_value(player))
        row = {
            "player": player_name,
            "position": player.position,
            "club": self.manager.club,
            "type": listing_type,
            "asking_price": max(0, price),
            "listed_day": self.day,
            "status": "available",
        }
        self.listings = [item for item in self.listings if not (item.get("player") == player_name and item.get("club") == self.manager.club)]
        self.listings.insert(0, row)
        self._message("Transfer Desk", f"{player_name} listed for {listing_type}", f"Asking price set to {price:,}.")
        return row

    def unlist_player(self, player_name: str) -> dict[str, Any]:
        before = len(self.listings)
        self.listings = [row for row in self.listings if not (row.get("player") == player_name and row.get("club") == self.manager.club)]
        if len(self.listings) == before:
            raise ValueError(f"{player_name!r} is not listed")
        self._message("Transfer Desk", f"{player_name} removed from list", "The player is no longer available.")
        return {"player": player_name, "removed": True}

    def loan_in(self, player_name: str, from_club: str, weeks: int = 8, fee: int = 0) -> dict[str, Any]:
        source = self.world.teams.get(from_club)
        target = self.world.teams[self.manager.club]
        if source is None:
            raise ValueError(f"unknown club: {from_club!r}")
        if from_club == self.manager.club:
            raise ValueError("player is already at your club")
        player = next((p for p in source.players if p.name == player_name), None)
        if player is None:
            raise ValueError(f"{player_name!r} is not at {from_club}")
        if len(target.players) >= 30:
            raise ValueError("squad is full (30 players)")
        weeks = max(1, min(52, int(weeks)))
        fee = max(0, int(fee))
        if fee > self.budget:
            raise ValueError("not enough budget for the loan fee")
        source.players.remove(player)
        target.players.append(player)
        self.budget -= fee
        loan = {
            "player": player_name,
            "position": player.position,
            "from_club": from_club,
            "to_club": self.manager.club,
            "weeks": weeks,
            "until_day": self.day + weeks * 7,
            "fee": fee,
        }
        self.loans.insert(0, loan)
        self._message("Loan Desk", f"{player_name} joins on loan", f"Loaned from {from_club} for {weeks} weeks for {fee:,}.")
        return loan

    def loan_out(self, player_name: str, to_club: str, weeks: int = 8) -> dict[str, Any]:
        target = self.world.teams.get(to_club)
        source = self.world.teams[self.manager.club]
        if target is None:
            raise ValueError(f"unknown club: {to_club!r}")
        if to_club == self.manager.club:
            raise ValueError("cannot loan a player to your own club")
        player = next((p for p in source.players if p.name == player_name), None)
        if player is None:
            raise ValueError(f"{player_name!r} is not in your squad")
        if len(target.players) >= 30:
            raise ValueError(f"{to_club} squad is full")
        weeks = max(1, min(52, int(weeks)))
        source.players.remove(player)
        target.players.append(player)
        loan = {
            "player": player_name,
            "position": player.position,
            "from_club": self.manager.club,
            "to_club": to_club,
            "weeks": weeks,
            "until_day": self.day + weeks * 7,
            "fee": 0,
        }
        self.loans.insert(0, loan)
        self._message("Loan Desk", f"{player_name} loaned to {to_club}", f"Loaned out for {weeks} weeks.")
        return loan

    def market_view(self) -> dict[str, Any]:
        return {
            "offers": [offer.as_dict() for offer in self.offers],
            "listings": list(self.listings),
            "loans": list(self.loans),
            "transfer_log": self.transfer_log[:12],
            "budget": self.budget,
        }

    def _message(self, sender: str, subject: str, body: str) -> None:
        self.inbox.insert(0, {"from": sender, "subject": subject, "body": body, "read": False})
        del self.inbox[30:]

    def _refresh_job_offers(self) -> None:
        offers: list[JobOffer] = []
        my = self.club_record(self.manager.club)
        my_elo = float(my["elo"]) if my else 1500.0
        for league in self.world._sorted_leagues():
            for name in league.teams:
                if name == self.manager.club:
                    continue
                team = self.world.teams[name]
                if team.elo >= my_elo - 25 and len(offers) < 6:
                    reason = "Looking for a new manager after an underwhelming campaign."
                    offers.append(
                        JobOffer(
                            club=name,
                            league_id=league.id,
                            league_name=self.league_names.get(league.id, league.name),
                            reason=reason,
                        )
                    )
        self.job_offers = offers[:6]

    def accept_job(self, club_name: str) -> dict[str, Any]:
        lookup = {name.lower(): name for name in self.world.teams}
        resolved = lookup.get(club_name.lower())
        if not resolved:
            raise ValueError(f"unknown club: {club_name!r}")
        old = self.manager.club
        self.manager.club = resolved
        # A new club means a new set of fixtures; rebuild the day calendar.
        self.calendar = {}
        self._simulators.clear()
        self.season_day = 0
        self.date_label = _season_start(self.world.season).isoformat()
        self._message("Board", f"Welcome to {resolved}", f"You have left {old} and taken charge of {resolved}. The board expects visible progress this season.")
        self._refresh_job_offers()
        return {"from": old, "to": resolved}

    def inbox_view(self) -> list[dict[str, Any]]:
        return list(self.inbox)

    def advance(
        self,
        *,
        seasons: int = 1,
        transfers: bool = True,
        transfer_activity: float = 0.10,
    ) -> list[dict[str, Any]]:
        seasons = max(1, int(seasons))
        reports: list[dict[str, Any]] = []
        for _ in range(seasons):
            club = self.world.teams[self.manager.club]
            club.elo -= self._applied_tactics_bonus
            self._applied_tactics_bonus = self._tactics_bonus()
            club.elo += self._applied_tactics_bonus
            record = self.world.play_season(transfers=transfers, transfer_activity=transfer_activity)
            summary = self._season_report(record)
            self.history.append(summary)
            reports.append(summary)
            # Fast-forward and the day calendar must never simulate the same
            # season twice.
            self.calendar = {}
            self._simulators.clear()
            self.season_day = 0
            self.date_label = _season_start(self.world.season).isoformat()
            self._refresh_job_offers()
        return reports

    def _season_report(self, record: dict[str, Any]) -> dict[str, Any]:
        my_club = self.manager.club
        my_league = None
        my_row = None
        my_position = None
        for league in record.get("leagues", []):
            for index, row in enumerate(league.get("table", []), start=1):
                if row.get("team") == my_club:
                    my_league = league
                    my_row = row
                    my_position = index
                    break
            if my_league:
                break
        promoted: dict[str, Any] | None = None
        relegated: dict[str, Any] | None = None
        for move in record.get("promotions", []):
            if my_club in move.get("promoted", []):
                promoted = move
            if my_club in move.get("relegated", []):
                relegated = move
        transfer_news = [t for t in record.get("transfers", []) if t.get("from") == my_club or t.get("to") == my_club]
        if my_row and my_league and my_position:
            pos = int(my_position)
            pts = int(my_row.get("points", 0) or 0)
            subject = f"Season review: {my_club} finish P{pos}"
            body = f"{my_club} finished {pos} in {my_league.get('name', '')} with {pts} points."
            if promoted:
                body += f" Promotion secured to {promoted.get('upper_name', '')}."
                self.manager.reputation = min(100, self.manager.reputation + 6)
            elif relegated:
                body += f" Relegated to {relegated.get('lower_name', '')}."
                self.manager.reputation = max(1, self.manager.reputation - 8)
            elif pos <= 4:
                body += " The board is delighted with the progress."
                self.manager.reputation = min(100, self.manager.reputation + 3)
            elif pos >= max(1, len(my_league.get('table', [])) - 3):
                body += " The board is concerned about the slide."
                self.manager.reputation = max(1, self.manager.reputation - 3)
            self._message("Board", subject, body)
        if transfer_news:
            lines = []
            for t in transfer_news[:8]:
                direction = "arrived from" if t.get("to") == my_club else "left for"
                other = t.get("from") if t.get("to") == my_club else t.get("to")
                lines.append(f"{t.get('player')} ({t.get('position')}) {direction} {other}")
            self._message("Director of Football", f"Transfer window: {my_club}", "\n".join(lines))
        return {
            "season": record.get("season"),
            "my_club": my_club,
            "league": my_league.get("name") if my_league else None,
            "position": my_position,
            "points": my_row.get("points") if my_row else None,
            "won": my_row.get("won") if my_row else None,
            "drawn": my_row.get("drawn") if my_row else None,
            "lost": my_row.get("lost") if my_row else None,
            "goal_difference": my_row.get("goal_difference") if my_row else None,
            "promoted": bool(promoted),
            "relegated": bool(relegated),
            "table": (my_league or {}).get("table", [])[:20],
            "transfers": transfer_news,
            "all_promotions": record.get("promotions", []),
            "world_season": record.get("season"),
        }

    def dashboard(self) -> dict[str, Any]:
        club = self.club_record(self.manager.club)
        league = self.club_league(self.manager.club)
        league_table = []
        if league:
            # Use last completed season table for this league when available.
            for season in reversed(self.world.history):
                for row in season.get("leagues", []):
                    if row.get("league_id") == league["id"]:
                        league_table = row.get("table", [])[:20]
                        break
                if league_table:
                    break
        players = [player for team in self.world.teams.values() for player in team.players]
        data_quality = {
            "clubs": len(self.world.teams),
            "players": len(players),
            "known_ages": sum(player.age is not None for player in players),
            "clubs_without_players": sum(not team.players for team in self.world.teams.values()),
            "clubs_under_16_players": sum(len(team.players) < 16 for team in self.world.teams.values()),
        }
        return {
            "season": self.season,
            "countries": self.world.countries,
            "manager": self.manager.as_dict(),
            "club": club,
            "league": league,
            "league_table": league_table,
            "inbox": self.inbox[:10],
            "job_offers": [offer.as_dict() for offer in self.job_offers],
            "history": self.history[-10:],
            "seed": self.seed,
            "logos": {"clubs": self.club_logos, "leagues": self.league_logos},
            "finances": self.finances(),
            "tactics": dict(self.tactics),
            "transfer_log": self.transfer_log[:12],
            "current_table": self.current_table(),
            "day": self.day,
            "date": self.date_label or _season_start(self.world.season).isoformat(),
            "weekday": self.current_date.strftime("%A"),
            "morale": round(self.morale, 3),
            "lineup": list(self.lineup),
            "day_view": self.day_view(),
            "market": self.market_view(),
            "academy": self.academy_view(),
            "scouting_region": self.scouting_region,
            "scout_reports": self.scout_reports[:3],
            "data_quality": data_quality,
        }

    def save(self, path: str | Path) -> None:
        path = Path(path)
        path.parent.mkdir(parents=True, exist_ok=True)
        payload = {
            "type": "fm27_manager_career",
            "version": 2,
            "manager": self.manager.as_dict(),
            "world": self.world.to_dict(),
            "league_names": self.league_names,
            "league_logos": self.league_logos,
            "club_logos": self.club_logos,
            "inbox": self.inbox,
            "job_offers": [o.as_dict() for o in self.job_offers],
            "history": self.history,
            "budget": self.budget,
            "tactics": self.tactics,
            "transfer_log": self.transfer_log,
            "_applied_tactics_bonus": self._applied_tactics_bonus,
            "seed": self.seed,
            "rng_state": list(self.world.rng.getstate()),
            "day": self.day,
            "season_day": self.season_day,
            "date_label": self.date_label,
            "calendar": self.calendar,
            "matches": self.matches,
            "offers": [offer.as_dict() for offer in self.offers],
            "listings": self.listings,
            "loans": self.loans,
            "lineup": self.lineup,
            "morale": self.morale,
            "actions_today": self.actions_today,
            "academy_manager": self.academy_manager,
            "academy": self.academy,
            "academy_last_intake_day": self.academy_last_intake_day,
            "scouting_region": self.scouting_region,
            "scout_reports": self.scout_reports,
        }
        path.write_text(json.dumps(payload, indent=2), encoding="utf-8")

    @classmethod
    def load(cls, path: str | Path, *, seed: int | None = None) -> "ManagerCareer":
        payload = json.loads(Path(path).read_text(encoding="utf-8"))
        if payload.get("type") != "fm27_manager_career":
            raise ValueError("not an FM27 manager career save")
        from football_sim.sim.career import Career

        resolved_seed = int(payload.get("seed", seed or 2027))
        world = Career.from_dict(payload["world"], rng=make_rng(resolved_seed))
        rng_state = payload.get("rng_state")
        if rng_state:
            version, internal, gauss = rng_state
            world.rng.setstate((version, tuple(internal), gauss))
        return cls(
            world=world,
            manager=ManagerProfile.from_dict(payload.get("manager", {})),
            league_names=dict(payload.get("league_names", {})),
            league_logos=dict(payload.get("league_logos", {})),
            club_logos=dict(payload.get("club_logos", {})),
            inbox=list(payload.get("inbox", [])),
            job_offers=[JobOffer.from_dict(o) for o in payload.get("job_offers", [])],
            history=list(payload.get("history", [])),
            budget=int(payload.get("budget", 0)),
            tactics=dict(payload.get("tactics", {"formation": "4-3-3", "mentality": "Balanced"})),
            transfer_log=list(payload.get("transfer_log", [])),
            _applied_tactics_bonus=float(payload.get("_applied_tactics_bonus", 0.0)),
            seed=resolved_seed,
            day=int(payload.get("day", 0)),
            season_day=int(payload.get("season_day", 0)),
            date_label=str(payload.get("date_label", "")),
            calendar=dict(payload.get("calendar", {})),
            matches=list(payload.get("matches", [])),
            offers=[TransferOffer.from_dict(row) for row in payload.get("offers", [])],
            listings=list(payload.get("listings", [])),
            loans=list(payload.get("loans", [])),
            lineup=list(payload.get("lineup", [])),
            morale=float(payload.get("morale", 1.0)),
            actions_today=list(payload.get("actions_today", [])),
            academy_manager=str(payload.get("academy_manager", "Unassigned")),
            academy=list(payload.get("academy", [])),
            academy_last_intake_day=int(payload.get("academy_last_intake_day", 0)),
            scouting_region=str(payload.get("scouting_region", "England")),
            scout_reports=list(payload.get("scout_reports", [])),
        )
