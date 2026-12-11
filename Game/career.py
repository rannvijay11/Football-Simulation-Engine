from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from football_sim.utils.rng import make_rng

from .data import load_world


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
            "logo": self.club_logos.get(team.name),
            "league": league,
            "squad_size": len(team.players),
            "avg_overall": round(sum(p.overall for p in team.players) / len(team.players), 3) if team.players else 0.0,
            "top_players": [
                {
                    "name": p.name,
                    "position": p.position,
                    "overall": round(p.overall, 2),
                    "fitness": round(p.fitness, 2),
                    "form": round(p.form, 2),
                }
                for p in players[:12]
            ],
        }

    def player_age(self, name: str) -> int:
        import hashlib
        digest = hashlib.blake2b(name.encode("utf-8"), digest_size=2).digest()
        return 18 + int.from_bytes(digest, "big") % 19

    def player_value(self, player: Any) -> int:
        age = self.player_age(player.name)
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
                        "value": value,
                        "wage": self.player_wage(player),
                        "club": club_name,
                        "club_logo": self.club_logos.get(club_name),
                    }
                )
        rows.sort(key=lambda r: (-r["overall"], r["value"], r["name"]))
        return rows[:limit]

    def sign_player(self, player_name: str, from_club: str) -> dict[str, Any]:
        source = self.world.teams.get(from_club)
        target = self.world.teams[self.manager.club]
        if source is None:
            raise ValueError(f"unknown club: {from_club!r}")
        player = next((p for p in source.players if p.name == player_name), None)
        if player is None:
            raise ValueError(f"{player_name!r} is not at {from_club}")
        if len(target.players) >= 30:
            raise ValueError("squad is full (30 players)")
        value = self.player_value(player)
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

    def sell_player(self, player_name: str) -> dict[str, Any]:
        club = self.world.teams[self.manager.club]
        if len(club.players) <= 14:
            raise ValueError("cannot sell below a 14-player squad")
        player = next((p for p in club.players if p.name == player_name), None)
        if player is None:
            raise ValueError(f"{player_name!r} is not in your squad")
        value = int(self.player_value(player) * 0.9)
        avg = self._squad_average()
        change = max(-30.0, min(0.0, -(player.overall - avg) * 180.0))
        club.players.remove(player)
        club.elo += change
        self.budget += value
        record = {"player": player.name, "position": player.position, "from": self.manager.club, "fee": value, "elo_change": round(change, 2)}
        self.transfer_log.insert(0, record)
        self._message("Director of Football", f"Sold {player.name}", f"{player.name} leaves for {value:,}. Estimated Elo impact: {change:+.1f}.")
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
        players = []
        for player in sorted(team.players, key=lambda p: (p.position, -p.overall, p.name)):
            players.append(
                {
                    "name": player.name,
                    "position": player.position,
                    "age": self.player_age(player.name),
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
            "players": players,
            "average_overall": round(sum(p.overall for p in team.players) / len(team.players), 2) if team.players else 0.0,
            "average_age": round(sum(self.player_age(p.name) for p in team.players) / len(team.players), 1) if team.players else 0.0,
        }

    def current_table(self) -> list[dict[str, Any]]:
        league = self.club_league(self.manager.club)
        if not league:
            return []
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
        return {
            "season": self.season,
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
        }

    def save(self, path: str | Path) -> None:
        path = Path(path)
        path.parent.mkdir(parents=True, exist_ok=True)
        payload = {
            "type": "fm27_manager_career",
            "version": 1,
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
        )
