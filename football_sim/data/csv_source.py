from __future__ import annotations

import csv
from pathlib import Path
from typing import Any, Iterable

from .models import Match, Player, Team


def build_team_name_map(teams: Iterable[Team]) -> dict[str, str]:
    """Map every known team name (canonical or alias) to the canonical name.

    Lookups are exact first; a case-insensitive fallback is also recorded so
    data files that differ only in capitalisation still resolve correctly.
    """
    names: dict[str, str] = {}
    folded: dict[str, str] = {}
    for team in teams:
        canonical = team.name.strip()
        names.setdefault(canonical, canonical)
        folded.setdefault(canonical.casefold(), canonical)
        for alias in team.aliases:
            alias = alias.strip()
            if not alias:
                continue
            names.setdefault(alias, canonical)
            folded.setdefault(alias.casefold(), canonical)
    # Case-insensitive fallback for names that were not matched exactly.
    for key, canonical in folded.items():
        names.setdefault(key, canonical)
    return names


def resolve_team_name(name: str, name_map: dict[str, str]) -> str:
    """Return the canonical team name for ``name`` (unchanged if unknown)."""
    clean = name.strip()
    return name_map.get(clean, name_map.get(clean.casefold(), clean))


def attach_players(teams: Iterable[Team], squads: dict[str, list[Player]]) -> list[str]:
    """Attach squads to teams, resolving alternate team names.

    Returns the squad keys that could not be matched to a team, so callers
    can surface useful diagnostics instead of silently dropping players.
    """
    team_list = list(teams)
    by_name = {team.name: team for team in team_list}
    name_map = build_team_name_map(team_list)
    unresolved: list[str] = []
    for team_name, players in squads.items():
        canonical = resolve_team_name(team_name, name_map)
        team = by_name.get(canonical)
        if team is None:
            unresolved.append(team_name)
        else:
            team.players = players
    return unresolved


def load_teams_csv(
    path: str | Path,
    players_path: str | Path | None = None,
) -> list[Team]:
    """Load teams from a CSV file.

    Required column: ``name``.
    Optional columns: ``attack``, ``defense``, ``elo``.

    If ``players_path`` is supplied, players are attached to their teams.
    """
    teams: list[Team] = []
    with Path(path).open(newline="", encoding="utf-8-sig") as handle:
        reader = csv.DictReader(handle)
        if reader.fieldnames is None:
            raise ValueError(f"{path} is empty")
        for row in reader:
            name = _value(row, ("name", "team", "club"))
            if not name:
                raise ValueError(f"missing team name in row: {row}")
            teams.append(
                Team(
                    name=name.strip(),
                    attack=_float(row, ("attack", "att"), default=1.0),
                    defense=_float(row, ("defense", "defence", "def"), default=1.0),
                    elo=_float(row, ("elo", "rating"), default=1500.0),
                    aliases=_list(row, ("aliases", "alias", "alt_names", "alternate_names")),
                )
            )

    if players_path is not None:
        squads = load_players_csv(players_path)
        attach_players(teams, squads)

    return teams


def load_players_csv(path: str | Path) -> dict[str, list[Player]]:
    """Load players from a CSV file.

    Required columns: team, name.
    Optional: position, finishing, creativity, defense, pace, stamina,
    discipline, goalkeeping, form, fitness, injured, minutes.
    Unknown/missing numeric values fall back to sensible defaults.
    """
    squads: dict[str, list[Player]] = {}
    with Path(path).open(newline="", encoding="utf-8-sig") as handle:
        reader = csv.DictReader(handle)
        if reader.fieldnames is None:
            raise ValueError(f"{path} is empty")
        for row_number, row in enumerate(reader, start=2):
            team = _value(row, ("team", "club", "team_name"))
            name = _value(row, ("name", "player", "player_name"))
            if not team or not name:
                raise ValueError(f"{path}:{row_number}: missing team or player name")
            position = (_value(row, ("position", "pos")) or "MF").strip().upper()
            if position not in {"GK", "DF", "MF", "FW"}:
                raise ValueError(f"{path}:{row_number}: invalid position {position!r} for {name}")
            try:
                player = Player(
                    name=name.strip(),
                    position=position,
                    finishing=_float(row, ("finishing", "fin", "shot"), default=1.0),
                    creativity=_float(row, ("creativity", "cre", "creation", "passing"), default=1.0),
                    defense=_float(row, ("defense", "defence", "def", "tackling"), default=1.0),
                    pace=_float(row, ("pace", "spd", "speed"), default=1.0),
                    stamina=_float(row, ("stamina", "sta", "endurance"), default=1.0),
                    discipline=_float(row, ("discipline", "dis", "composure"), default=1.0),
                    goalkeeping=_float(row, ("goalkeeping", "gk", "keeping"), default=1.0),
                    form=_float(row, ("form",), default=1.0),
                    fitness=_float(row, ("fitness", "fit"), default=1.0),
                    injured=_bool(row, ("injured", "injury")),
                    minutes=int(_float(row, ("minutes", "mins"), default=0.0)),
                    age=(
                        int(_float(row, ("age", "player_age"), default=0.0))
                        if _value(row, ("age", "player_age")) is not None
                        else None
                    ),
                    market_value=(
                        int(_float(row, ("market_value_eur", "market_value", "value"), default=0.0))
                        if _value(row, ("market_value_eur", "market_value", "value")) is not None
                        else None
                    ),
                    personality=_value(row, ("personality", "temperament")) or "",
                )
            except ValueError as exc:
                raise ValueError(f"{path}:{row_number}: {exc}") from exc
            squads.setdefault(team.strip(), []).append(player)
    return squads


def load_matches_csv(path: str | Path, aliases: dict[str, str] | None = None) -> list[Match]:
    """Load historical results from a CSV file.

    Accepted headers include ``home``/``home_team``,
    ``away``/``away_team``, ``home_goals``/``home_score``/``hg`` and
    ``away_goals``/``away_score``/``ag``.  ``date`` is optional.

    ``aliases`` maps alternate team names to their canonical names, so
    results written with a different spelling still line up with the teams.
    """
    matches: list[Match] = []
    name_map = aliases or {}
    with Path(path).open(newline="", encoding="utf-8-sig") as handle:
        reader = csv.DictReader(handle)
        if reader.fieldnames is None:
            raise ValueError(f"{path} is empty")
        for row in reader:
            home = _value(row, ("home", "home_team", "home_team_name"))
            away = _value(row, ("away", "away_team", "away_team_name"))
            home_goals = _value(row, ("home_goals", "home_score", "hg", "fthg"))
            away_goals = _value(row, ("away_goals", "away_score", "ag", "ftag"))
            if not home or not away or home_goals is None or away_goals is None:
                raise ValueError(f"incomplete match row: {row}")
            matches.append(
                Match(
                    home=resolve_team_name(home, name_map),
                    away=resolve_team_name(away, name_map),
                    home_goals=int(float(home_goals)),
                    away_goals=int(float(away_goals)),
                    date=_value(row, ("date", "match_date", "kickoff")),
                    neutral=_bool(row, ("neutral", "neutral_venue")),
                )
            )
    return matches


def load_league(directory: str | Path) -> tuple[list[Team], list[Match]]:
    """Load ``teams.csv``, optional ``players.csv`` and ``matches.csv``."""
    root = Path(directory)
    teams_path = root / "teams.csv"
    if not teams_path.exists():
        raise FileNotFoundError(f"{teams_path} does not exist")
    players_path = root / "players.csv"
    teams = load_teams_csv(teams_path, players_path if players_path.exists() else None)

    matches_path = root / "matches.csv"
    matches = (
        load_matches_csv(matches_path, build_team_name_map(teams))
        if matches_path.exists()
        else []
    )
    return teams, matches


def _value(row: dict[str, Any], names: Iterable[str]) -> str | None:
    for name in names:
        if name in row:
            value = row[name]
            if value is not None and str(value).strip() != "":
                return str(value)
    return None


def _float(row: dict[str, Any], names: Iterable[str], default: float) -> float:
    value = _value(row, names)
    if value is None:
        return default
    try:
        return float(value)
    except ValueError as exc:
        raise ValueError(f"expected a number for {names}, got {value!r}") from exc


def _bool(row: dict[str, Any], names: Iterable[str]) -> bool:
    value = _value(row, names)
    if value is None:
        return False
    return value.strip().lower() in {"1", "true", "yes", "y"}


def _list(row: dict[str, Any], names: Iterable[str]) -> list[str]:
    """Parse a delimited list cell (``;`` or ``|`` separated)."""
    value = _value(row, names)
    if value is None:
        return []
    parts: list[str] = []
    for chunk in value.replace("|", ";").split(";"):
        item = chunk.strip()
        if item and item not in parts:
            parts.append(item)
    return parts
