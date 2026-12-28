"""Multi-season career simulation.

This is deliberately separate from the single-season commands.  A career
world loads the current-season league packs into memory, simulates every
league at once, updates Elo ratings, applies promotion/relegation (including
promotion play-offs), and can optionally move players between clubs.

Nothing here writes to ``data/``; a career only changes its own in-memory
teams.  Use :meth:`Career.save` / :meth:`Career.load` to keep a career in a
JSON file.
"""

from __future__ import annotations

import copy
import hashlib
import json
import math
import random
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterable, Sequence

from ..config import DEFAULT_BASE_GOALS, DEFAULT_HOME_ADVANTAGE, DEFAULT_RHO
from ..data.models import Player, Team
from ..data.packs import load_index, load_pack
from ..ratings.elo import EloRatings
from ..ratings.models import PoissonModel
from ..utils.rng import make_rng
from .season import SeasonResult, SeasonSimulator
from .tournament import KnockoutSimulator, TournamentResult

# How strongly an Elo difference changes expected goals.  A 400-point gap
# gives roughly a 2:1 goal ratio (exp(2 * 0.35)).
ELO_GOALS_SCALE = 0.35

# Pack Elo ratings are normalised inside each league (every pack has a mean
# near 1500), which says nothing about the gap *between* divisions.  Career
# ratings live on one world scale, so each tier below the top starts this
# many Elo points lower.  Promoted clubs then begin as underdogs and have to
# earn their new level, while relegated clubs are strong in the lower tier.
TIER_ELO_GAP = 120.0

# Career squads are derived from real pack squads, but the packs are uneven:
# some leagues carry detailed player ratings, while others repeat the same
# placeholder ratings for every player.  A career needs player quality to
# differ between clubs so a transfer window can actually move a team.  These
# two scales create that variation in memory only (the pack files are never
# touched): a club near the top of its division gets better players, and a
# small deterministic jitter gives each player an individual quality.
CLUB_SQUAD_ELO_SCALE = 0.10
PLAYER_QUALITY_JITTER = 0.035

# A transfer changes a club's Elo by (incoming overall - outgoing overall)
# times this scale, capped per player so one window cannot rewrite a league.
TRANSFER_ELO_SCALE = 180.0
TRANSFER_ELO_CAP = 30.0
TRANSFER_WINDOW_ELO_CAP = 80.0

CAREER_VERSION = 1

# Promotion slots for the bundled countries.  A slot is a place in the
# upper division, so ``3`` means two automatic places plus the play-off
# winner (the last slot).  The bottom league in a country simply has nowhere
# to relegate to, so it is left alone.
PROMOTION_SLOTS: dict[str, dict[tuple[int, int], int]] = {
    "England": {(1, 2): 3, (2, 3): 3, (3, 4): 4},
    "Spain": {(1, 2): 3},
    "Germany": {(1, 2): 3},
    "France": {(1, 2): 3},
    "Italy": {(1, 2): 3},
}

DEFAULT_PROMOTION_SLOTS = 3


def _season_label(year: int) -> str:
    return f"{year}-{str(year + 1)[-2:]}"


_SEASON_SUFFIX = re.compile(r"\s*\((?:19|20)\d{2}(?:[-/](?:\d{2}|\d{4}))?\)\s*$")


def _strip_season_suffix(name: str) -> str:
    """Turn ``"Premier League (2026-27)"`` into ``"Premier League"``.

    Career leagues keep a season-independent name, because a career league
    outlives the pack season it was loaded from.
    """
    stripped = _SEASON_SUFFIX.sub("", name).strip()
    return stripped or name


def _available_countries(data_dir: str | Path | None = None) -> list[str]:
    """List countries that have at least one bundled league pack."""
    index = load_index(data_dir)
    countries = {
        str(item.get("country") or "International")
        for item in index.get("leagues", [])
        if item.get("id")
    }
    return sorted(countries)


def _latest_season_marker(index: dict[str, Any]) -> str:
    """The newest season in an index, as a four-digit starting year."""
    markers = sorted(
        {
            str(item.get("season", ""))[:4]
            for item in index.get("leagues", [])
            if item.get("season")
        }
    )
    if not markers:
        return ""
    marker = markers[-1]
    return marker if marker.isdigit() else ""


def _matches_season(season: Any, pack_id: str, marker: str) -> bool:
    """Whether a pack belongs to the requested four-digit season year."""
    if not marker:
        return True
    text = str(season or "")
    if text:
        return text[:4] == marker
    return f"_{marker}_" in pack_id


_QUALITY_ATTRIBUTES = (
    "finishing",
    "creativity",
    "defense",
    "pace",
    "stamina",
    "goalkeeping",
)


def _player_quality_offset(name: str) -> float:
    """A stable value in ``[-1, 1]`` for a player name."""
    digest = hashlib.blake2b(name.encode("utf-8"), digest_size=8).digest()
    return (int.from_bytes(digest, "big") / 2**64) * 2.0 - 1.0


def _prepare_career_squads(
    leagues: Iterable[CareerLeague], teams: dict[str, Team]
) -> None:
    """Give career squads division-relative quality, in memory only.

    Some packs contain real, varied player ratings; others repeat the same
    placeholder for every player.  Career transfers need a difference in
    player quality to have an effect, so this paints each squad with its
    club's position in the division plus a small deterministic per-player
    jitter.  It never writes to ``data/``.
    """
    for league in leagues:
        members = [teams[name] for name in league.teams if name in teams]
        if not members:
            continue
        mean_elo = sum(team.elo for team in members) / len(members)
        for team in members:
            club_delta = (team.elo - mean_elo) / 400.0
            club_factor = 1.0 + CLUB_SQUAD_ELO_SCALE * club_delta
            for player in team.players:
                jitter = PLAYER_QUALITY_JITTER * _player_quality_offset(
                    f"{player.name}|{player.position}"
                )
                factor = max(0.65, club_factor + jitter)
                for attribute in _QUALITY_ATTRIBUTES:
                    setattr(player, attribute, getattr(player, attribute) * factor)


@dataclass
class CareerLeague:
    """One league inside a career world."""

    id: str
    name: str
    country: str
    level: int
    teams: list[str] = field(default_factory=list)

    def as_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "name": self.name,
            "country": self.country,
            "level": self.level,
            "teams": list(self.teams),
        }

    @classmethod
    def from_dict(cls, payload: dict[str, Any]) -> "CareerLeague":
        return cls(
            id=str(payload["id"]),
            name=str(payload.get("name", payload["id"])),
            country=str(payload.get("country", "")),
            level=int(payload.get("level", 1)),
            teams=list(payload.get("teams", [])),
        )


@dataclass
class LeagueSeason:
    league_id: str
    name: str
    country: str
    level: int
    champion: str
    table: list[dict[str, Any]] = field(default_factory=list)

    def as_dict(self) -> dict[str, Any]:
        return {
            "league_id": self.league_id,
            "name": self.name,
            "country": self.country,
            "level": self.level,
            "champion": self.champion,
            "table": self.table,
        }


@dataclass
class PromotionMove:
    country: str
    upper_id: str
    upper_name: str
    lower_id: str
    lower_name: str
    slots: int
    relegated: list[str]
    promoted: list[str]
    automatic: list[str]
    playoff_teams: list[str]
    playoff_winner: str | None = None
    playoff_rounds: list[dict[str, Any]] = field(default_factory=list)

    def as_dict(self) -> dict[str, Any]:
        return {
            "country": self.country,
            "upper_id": self.upper_id,
            "upper_name": self.upper_name,
            "lower_id": self.lower_id,
            "lower_name": self.lower_name,
            "slots": self.slots,
            "relegated": self.relegated,
            "promoted": self.promoted,
            "automatic": self.automatic,
            "playoff_teams": self.playoff_teams,
            "playoff_winner": self.playoff_winner,
            "playoff_rounds": self.playoff_rounds,
        }


class Career:
    """An in-memory multi-season football world.

    The career owns its own copies of every club.  Pack files are read once,
    when the world is built; all later changes (Elo, promotions, temporary
    transfers) live only in this object or in a saved career JSON file.
    """

    def __init__(
        self,
        leagues: Sequence[CareerLeague],
        teams: dict[str, Team],
        *,
        season: int = 2026,
        rng: random.Random | None = None,
        history: list[dict[str, Any]] | None = None,
        copy_teams: bool = True,
    ) -> None:
        self.leagues = {league.id: career_league(league) for league in leagues}
        # ``copy_teams=False`` is used by :meth:`from_packs`, which already owns
        # freshly parsed teams.  Skipping the copy there halves construction
        # time on large data sets without sharing state between careers.
        self.teams = (
            {name: copy.deepcopy(team) for name, team in teams.items()}
            if copy_teams
            else dict(teams)
        )
        self.season = int(season)
        self.rng = rng or make_rng()
        self.history: list[dict[str, Any]] = list(history or [])
        self._validate()

    # ------------------------------------------------------------------
    # construction / persistence
    # ------------------------------------------------------------------
    @classmethod
    def from_packs(
        cls,
        *,
        countries: Iterable[str] | None = None,
        season_marker: str | None = None,
        data_dir: str | Path | None = None,
        rng: random.Random | None = None,
        season: int | None = None,
    ) -> "Career":
        """Build a career world from the newest season's league packs.

        ``season_marker`` defaults to the latest season found in the data
        index, so the career always starts from the current squads.  Pass an
        empty string to include every pack, or a marker such as ``"2026"`` to
        pin a specific season.
        """
        wanted = {country.strip().lower() for country in countries or [] if country.strip()}
        index = load_index(data_dir)
        if season_marker is None:
            season_marker = _latest_season_marker(index)
        if season is None:
            season = int(season_marker) if season_marker.isdigit() else 2026
        teams: dict[str, Team] = {}
        leagues: list[CareerLeague] = []
        seen_ids: set[str] = set()

        for item in index.get("leagues", []):
            pack_id = str(item.get("id", ""))
            if not pack_id:
                continue
            # Filter on the index first: it carries country/level/season, so a
            # one-country career never has to read the other 40 packs.
            index_country = str(item.get("country") or "")
            index_season = str(item.get("season") or "")
            if wanted and index_country.lower() not in wanted:
                continue
            if season_marker and index_season and not _matches_season(
                index_season, pack_id, season_marker
            ):
                continue
            try:
                pack_teams, _matches, meta = load_pack(
                    "league", pack_id, data_dir, with_matches=False
                )
            except Exception:
                continue
            if len(pack_teams) < 2:
                continue
            pack_season = str(meta.get("season", ""))
            if season_marker and not _matches_season(pack_season, pack_id, season_marker):
                continue
            country = str(meta.get("country") or index_country or "International")
            if wanted and country.lower() not in wanted:
                continue
            level = int(meta.get("level") or item.get("level") or 1)
            if pack_id in seen_ids:
                continue
            seen_ids.add(pack_id)

            league = CareerLeague(
                id=pack_id,
                name=_strip_season_suffix(str(meta.get("name") or item.get("name") or pack_id)),
                country=country,
                level=level,
                teams=[team.name for team in pack_teams],
            )
            for team in pack_teams:
                existing = teams.get(team.name)
                if existing is not None:
                    # A club can only be in one league; keep the first copy.
                    if team.name not in league.teams:
                        league.teams.append(team.name)
                    continue
                # ``load_pack`` returns fresh objects; ``Career.__init__`` is
                # told not to copy again, so take ownership directly.
                world_team = team
                # Move pack ratings onto the single career-wide Elo scale.
                world_team.elo -= TIER_ELO_GAP * (level - 1)
                teams[team.name] = world_team
            leagues.append(league)

        if not leagues:
            raise ValueError("no current-season leagues found for this career")
        leagues.sort(key=lambda league: (league.country, league.level, league.name))
        _prepare_career_squads(leagues, teams)
        return cls(leagues, teams, season=season, rng=rng, copy_teams=False)

    @classmethod
    def load(cls, path: str | Path, *, rng: random.Random | None = None) -> "Career":
        payload = json.loads(Path(path).read_text(encoding="utf-8"))
        state_type = payload.get("type")
        if state_type and state_type != "career_state":
            raise ValueError(
                f"{path} is a {state_type!r} file, not a career state "
                "(create one with `football-sim career --save PATH`)"
            )
        if int(payload.get("version", 0) or 0) > CAREER_VERSION:
            raise ValueError(
                f"{path} was written by a newer career format "
                f"(version {payload.get('version')}); this build supports {CAREER_VERSION}"
            )
        return cls.from_dict(payload, rng=rng)

    @classmethod
    def from_dict(cls, payload: dict[str, Any], *, rng: random.Random | None = None) -> "Career":
        leagues = [CareerLeague.from_dict(row) for row in payload.get("leagues", [])]
        teams: dict[str, Team] = {}
        for row in payload.get("teams", []):
            players = [_player_from_dict(p) for p in row.get("players", [])]
            team = Team(
                name=str(row["name"]),
                attack=float(row.get("attack", 1.0)),
                defense=float(row.get("defense", 1.0)),
                elo=float(row.get("elo", 1500.0)),
                players=players,
                personality=str(row.get("personality", "")),
            )
            teams[team.name] = team
        return cls(
            leagues,
            teams,
            season=int(payload.get("season", 2026)),
            rng=rng,
            history=list(payload.get("history", [])),
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "type": "career_state",
            "version": CAREER_VERSION,
            "season": self.season,
            "leagues": [league.as_dict() for league in self._sorted_leagues()],
            "teams": [_team_to_dict(self.teams[name]) for name in sorted(self.teams)],
            "history": self.history,
        }

    def save(self, path: str | Path) -> None:
        Path(path).write_text(json.dumps(self.to_dict(), indent=2), encoding="utf-8")

    @property
    def season_label(self) -> str:
        return _season_label(self.season)

    @property
    def countries(self) -> list[str]:
        return sorted({league.country for league in self.leagues.values() if league.country})

    def summary(self) -> dict[str, Any]:
        """A compact description of the career world for CLI/UI output."""
        return {
            "season": self.season_label,
            "year": self.season,
            "countries": self.countries,
            "teams": len(self.teams),
            "seasons_played": len(self.history),
            "leagues": [
                {
                    "id": league.id,
                    "name": league.name,
                    "country": league.country,
                    "level": league.level,
                    "teams": len(league.teams),
                }
                for league in self._sorted_leagues()
            ],
        }

    # ------------------------------------------------------------------
    # simulation
    # ------------------------------------------------------------------
    def play_season(
        self,
        *,
        transfers: bool = False,
        transfer_activity: float = 0.10,
    ) -> dict[str, Any]:
        """Simulate one season across every league in the world."""
        label = _season_label(self.season)
        results: dict[str, SeasonResult] = {}
        summaries: list[LeagueSeason] = []

        for league in self._sorted_leagues():
            model, team_objects = self._league_model(league)
            simulator = SeasonSimulator(model, team_objects, rng=self.rng, double=True)
            result = simulator.simulate(include_results=True, use_playbyplay=False)
            results[league.id] = result
            summaries.append(
                LeagueSeason(
                    league_id=league.id,
                    name=league.name,
                    country=league.country,
                    level=league.level,
                    champion=result.champion,
                    table=[row.as_dict() for row in result.table],
                )
            )

        # Update Elo from every match before promotion/relegation and the
        # transfer window, so the next season starts from fresh ratings.
        before = {name for league in self.leagues.values() for name in league.teams}
        self._update_elo(results)
        moves = self._promotion_moves(results)
        self._apply_moves(moves)
        # A club must never be in two leagues or vanish from the world.
        self._validate()
        after = {name for league in self.leagues.values() for name in league.teams}
        if after != before:
            raise RuntimeError("promotion/relegation changed the set of clubs")

        transfer_records: list[dict[str, Any]] = []
        if transfers:
            transfer_records = self._simulate_transfers(
                label, activity=transfer_activity
            )

        record = {
            "season": label,
            "year": self.season,
            "leagues": [summary.as_dict() for summary in summaries],
            "promotions": [move.as_dict() for move in moves],
            "transfers": transfer_records,
        }
        self.history.append(record)
        self.season += 1
        return record

    def _sorted_leagues(self) -> list[CareerLeague]:
        return sorted(
            self.leagues.values(),
            key=lambda league: (league.country, league.level, league.name),
        )

    def _league_teams(self, league: CareerLeague) -> list[Team]:
        """Derive league-relative ratings from each club's Elo rating."""
        names = [name for name in league.teams if name in self.teams]
        if not names:
            return []
        mean_elo = sum(self.teams[name].elo for name in names) / len(names)
        derived: list[Team] = []
        for name in names:
            source = self.teams[name]
            delta = (source.elo - mean_elo) / 400.0
            derived.append(
                Team(
                    name=source.name,
                    attack=math.exp(ELO_GOALS_SCALE * delta),
                    defense=math.exp(-ELO_GOALS_SCALE * delta),
                    elo=source.elo,
                    players=[],
                    personality=source.personality,
                )
            )
        return derived

    def _league_model(self, league: CareerLeague) -> tuple[PoissonModel, list[Team]]:
        team_objects = self._league_teams(league)
        model = PoissonModel(
            {team.name: team for team in team_objects},
            base_goals=DEFAULT_BASE_GOALS,
            home_advantage=DEFAULT_HOME_ADVANTAGE,
            rho=DEFAULT_RHO,
        )
        return model, team_objects

    def _update_elo(self, results: dict[str, SeasonResult]) -> None:
        ratings = EloRatings(
            {name: team.elo for name, team in self.teams.items()},
            home_advantage=60.0,
            k_factor=20.0,
        )
        for result in results.values():
            for match in result.results:
                ratings.update(
                    match.home,
                    match.away,
                    match.home_goals,
                    match.away_goals,
                )
        for name, team in self.teams.items():
            team.elo = ratings.rating(name)

    # ------------------------------------------------------------------
    # promotion / relegation
    # ------------------------------------------------------------------
    def _promotion_slots(self, country: str, upper_level: int, lower_level: int) -> int:
        """Promotion/relegation slots between two tiers of one country.

        Countries without an explicit entry use a sensible default; the
        bottom tier of a country has no lower league, so it is never asked.
        """
        configured = PROMOTION_SLOTS.get(country, {}).get((upper_level, lower_level))
        if configured is None:
            return DEFAULT_PROMOTION_SLOTS
        return int(configured)

    def _promotion_moves(self, results: dict[str, SeasonResult]) -> list[PromotionMove]:
        by_country: dict[str, list[CareerLeague]] = {}
        for league in self._sorted_leagues():
            by_country.setdefault(league.country, []).append(league)

        moves: list[PromotionMove] = []
        for country, leagues in by_country.items():
            by_level: dict[int, CareerLeague] = {}
            ambiguous = False
            for league in leagues:
                if league.level in by_level:
                    # Two parallel divisions at the same level: do not guess
                    # which one promotes into which.
                    ambiguous = True
                    break
                by_level[league.level] = league
            if ambiguous:
                continue
            levels = sorted(by_level)
            for upper_level, lower_level in zip(levels, levels[1:]):
                if lower_level != upper_level + 1:
                    continue
                upper = by_level[upper_level]
                lower = by_level[lower_level]
                upper_result = results.get(upper.id)
                lower_result = results.get(lower.id)
                if not upper_result or not lower_result:
                    continue
                slots = self._promotion_slots(country, upper.level, lower.level)
                slots = min(
                    slots,
                    max(0, len(upper_result.table) - 1),
                    max(0, len(lower_result.table) - 1),
                )
                if slots <= 0:
                    continue

                upper_table = upper_result.table
                lower_table = lower_result.table
                relegated = [row.team for row in upper_table[-slots:]]

                # The last promotion slot is decided by a play-off between the
                # best teams that did not go up automatically.  With only one
                # slot there is no room for a play-off winner.
                if slots >= 2:
                    automatic_count = slots - 1
                else:
                    automatic_count = slots
                automatic = [row.team for row in lower_table[:automatic_count]]
                playoff_teams: list[str] = []
                if slots >= 2:
                    playoff_teams = [
                        row.team
                        for row in lower_table[automatic_count : automatic_count + 4]
                    ]

                playoff_winner: str | None = None
                playoff_rounds: list[dict[str, Any]] = []
                if len(playoff_teams) >= 2:
                    model, _ = self._league_model(lower)
                    cup = KnockoutSimulator(model, rng=self.rng)
                    tournament: TournamentResult = cup.simulate(
                        playoff_teams, randomize=False
                    )
                    playoff_winner = tournament.champion
                    playoff_rounds = [round_.as_dict() for round_ in tournament.rounds]
                elif len(playoff_teams) == 1:
                    playoff_winner = playoff_teams[0]

                promoted = list(automatic)
                if playoff_winner and playoff_winner not in promoted:
                    promoted.append(playoff_winner)
                # Fill any shortfall (for example a tiny league) from the
                # next-best teams so league sizes stay balanced.
                for row in lower_table:
                    if len(promoted) >= slots:
                        break
                    if row.team not in promoted:
                        promoted.append(row.team)
                promoted = promoted[:slots]

                moves.append(
                    PromotionMove(
                        country=country,
                        upper_id=upper.id,
                        upper_name=upper.name,
                        lower_id=lower.id,
                        lower_name=lower.name,
                        slots=slots,
                        relegated=relegated,
                        promoted=promoted,
                        automatic=automatic,
                        playoff_teams=playoff_teams,
                        playoff_winner=playoff_winner,
                        playoff_rounds=playoff_rounds,
                    )
                )
        return moves

    def _apply_moves(self, moves: Sequence[PromotionMove]) -> None:
        # Compute all moves from the old tables first, then apply them, so a
        # club relegated from tier 1 cannot also be relegated from tier 2 in
        # the same season.
        for move in moves:
            upper = self.leagues[move.upper_id]
            lower = self.leagues[move.lower_id]
            relegated = set(move.relegated)
            promoted = set(move.promoted)
            upper.teams = [name for name in upper.teams if name not in relegated]
            upper.teams.extend(name for name in move.promoted if name not in upper.teams)
            lower.teams = [name for name in lower.teams if name not in promoted]
            lower.teams.extend(name for name in move.relegated if name not in lower.teams)

    # ------------------------------------------------------------------
    # optional transfers
    # ------------------------------------------------------------------
    def _simulate_transfers(
        self,
        season_label: str,
        *,
        activity: float,
    ) -> list[dict[str, Any]]:
        activity = max(0.0, min(1.0, float(activity)))
        if activity <= 0:
            return []
        # Transfers stay inside a division: it keeps the market plausible and
        # means a window cannot suddenly make a fourth-tier club a title
        # contender in the top flight.
        pools: list[list[Team]] = []
        for league in self._sorted_leagues():
            clubs = [
                self.teams[name]
                for name in league.teams
                if name in self.teams and self.teams[name].players
            ]
            if len(clubs) >= 2:
                pools.append(clubs)
        if not pools:
            return []
        total_clubs = sum(len(pool) for pool in pools)
        swaps = max(1, int(total_clubs * activity))
        records: list[dict[str, Any]] = []
        moved: set[int] = set()
        window_elo: dict[str, float] = {}

        for _ in range(swaps):
            pool = self.rng.choice(pools)
            first, second = self.rng.sample(pool, 2)
            positions = [
                position
                for position in ("GK", "DF", "MF", "FW")
                if _count_position(first, position) >= 2
                and _count_position(second, position) >= 2
            ]
            if not positions:
                continue
            position = self.rng.choice(positions)
            first_players = [
                p for p in first.players if p.position == position and id(p) not in moved
            ]
            second_players = [
                p for p in second.players if p.position == position and id(p) not in moved
            ]
            if not first_players or not second_players:
                continue
            first_player = self.rng.choice(first_players)
            # Prefer a like-for-like replacement so squads keep their shape.
            close = [
                p
                for p in second_players
                if abs(p.overall - first_player.overall) <= 0.30
            ]
            second_player = self.rng.choice(close or second_players)

            first_quality = first_player.overall
            second_quality = second_player.overall
            # The first club loses first_player (who leaves) and gains
            # second_player (who arrives), and vice versa for the second club.
            first_change = (second_quality - first_quality) * TRANSFER_ELO_SCALE
            second_change = (first_quality - second_quality) * TRANSFER_ELO_SCALE
            first_change = _clamp_transfer_change(
                first, first_change, window_elo
            )
            second_change = _clamp_transfer_change(
                second, second_change, window_elo
            )

            first.players.remove(first_player)
            second.players.remove(second_player)
            first.players.append(second_player)
            second.players.append(first_player)
            moved.add(id(first_player))
            moved.add(id(second_player))
            first.elo += first_change
            second.elo += second_change

            records.append(
                {
                    "season": season_label,
                    "player": first_player.name,
                    "from": first.name,
                    "to": second.name,
                    "position": first_player.position,
                    "rating": round(first_quality, 3),
                    "elo_change": round(second_change, 2),
                }
            )
            records.append(
                {
                    "season": season_label,
                    "player": second_player.name,
                    "from": second.name,
                    "to": first.name,
                    "position": second_player.position,
                    "rating": round(second_quality, 3),
                    "elo_change": round(first_change, 2),
                }
            )
        return records

    # ------------------------------------------------------------------
    # validation
    # ------------------------------------------------------------------
    def _validate(self) -> None:
        if not self.leagues:
            raise ValueError("a career needs at least one league")
        seen: dict[str, str] = {}
        for league in self.leagues.values():
            if len(league.teams) < 2:
                raise ValueError(f"league {league.id!r} needs at least two teams")
            for name in league.teams:
                if name not in self.teams:
                    raise ValueError(f"team {name!r} is missing from the career world")
                if name in seen:
                    raise ValueError(
                        f"team {name!r} appears in both {seen[name]!r} and {league.id!r}"
                    )
                seen[name] = league.id


def career_league(league: CareerLeague) -> CareerLeague:
    """Return a defensive copy of a league definition."""
    return CareerLeague(
        id=league.id,
        name=league.name,
        country=league.country,
        level=league.level,
        teams=list(league.teams),
    )


def _count_position(team: Team, position: str) -> int:
    return sum(1 for player in team.players if player.position == position)


def _clamp_transfer_change(
    team: Team, change: float, window: dict[str, float]
) -> float:
    """Clamp one transfer's Elo move and the club's whole-window total."""
    change = max(-TRANSFER_ELO_CAP, min(TRANSFER_ELO_CAP, change))
    used = window.get(team.name, 0.0)
    if change > 0:
        room = max(0.0, TRANSFER_WINDOW_ELO_CAP - max(used, 0.0))
        change = min(change, room)
    else:
        room = max(0.0, TRANSFER_WINDOW_ELO_CAP - max(-used, 0.0))
        change = max(change, -room)
    window[team.name] = used + change
    return change


def _player_to_dict(player: Player) -> dict[str, Any]:
    return {
        "name": player.name,
        "position": player.position,
        "finishing": player.finishing,
        "creativity": player.creativity,
        "defense": player.defense,
        "pace": player.pace,
        "stamina": player.stamina,
        "discipline": player.discipline,
        "goalkeeping": player.goalkeeping,
        "form": player.form,
        "fitness": player.fitness,
        "injured": player.injured,
        "minutes": player.minutes,
        "age": player.age,
        "market_value": player.market_value,
        "personality": player.personality,
    }


def _player_from_dict(payload: dict[str, Any]) -> Player:
    return Player(
        name=str(payload["name"]),
        position=str(payload.get("position", "MF")),
        finishing=float(payload.get("finishing", 1.0)),
        creativity=float(payload.get("creativity", 1.0)),
        defense=float(payload.get("defense", 1.0)),
        pace=float(payload.get("pace", 1.0)),
        stamina=float(payload.get("stamina", 1.0)),
        discipline=float(payload.get("discipline", 1.0)),
        goalkeeping=float(payload.get("goalkeeping", 1.0)),
        form=max(0.5, min(1.5, float(payload.get("form", 1.0)))),
        fitness=max(0.5, min(1.2, float(payload.get("fitness", 1.0)))),
        injured=bool(payload.get("injured", False)),
        minutes=int(payload.get("minutes", 0)),
        age=int(payload["age"]) if payload.get("age") is not None else None,
        market_value=int(payload["market_value"]) if payload.get("market_value") is not None else None,
        personality=str(payload.get("personality", "")),
    )


def _team_to_dict(team: Team) -> dict[str, Any]:
    return {
        "name": team.name,
        "attack": team.attack,
        "defense": team.defense,
        "elo": team.elo,
        "players": [_player_to_dict(player) for player in team.players],
        "personality": team.personality,
    }
