from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any

from football_sim.data.csv_source import load_teams_csv
from football_sim.data.packs import load_index, resolve_pack
from football_sim.sim.career import Career, _latest_season_marker, _matches_season

from .logos import ensure_logo


@dataclass
class WorldPack:
    career: Career
    league_names: dict[str, str]
    league_logos: dict[str, str | None]
    club_logos: dict[str, str | None]


def load_world(
    *,
    countries: list[str] | None = None,
    data_dir: str | Path | None = None,
) -> WorldPack:
    """Load the real 2026-27 squads into a career world plus logo metadata."""
    index = load_index(data_dir)
    marker = _latest_season_marker(index)
    wanted = {c.strip().lower() for c in (countries or []) if c.strip()}
    career = Career.from_packs(countries=countries or None, data_dir=data_dir)

    league_names = {league.id: league.name for league in career._sorted_leagues()}
    league_logos = {league.id: ensure_logo("league", league.id) for league in career._sorted_leagues()}
    club_logos = {name: ensure_logo("club", name) for name in career.teams}

    # Keep a stable order and ensure every league has a logo lookup even when
    # country filtering reduced the visible set.
    for item in index.get("leagues", []):
        if not _matches_season(item.get("season"), str(item.get("id", "")), marker):
            continue
        country = str(item.get("country", ""))
        if wanted and country.lower() not in wanted:
            continue
        name = str(item.get("name", item.get("id", ""))).replace(f" ({marker}-{str(int(marker)+1)[-2:]})", "") if marker.isdigit() else str(item.get("name", ""))
        league_names.setdefault(str(item["id"]), name)
        league_logos.setdefault(str(item["id"]), ensure_logo("league", str(item["id"])))

    return WorldPack(career=career, league_names=league_names, league_logos=league_logos, club_logos=club_logos)


def club_catalog(*, data_dir: str | Path | None = None) -> list[dict[str, Any]]:
    """List playable clubs without building the heavy career world.

    Used by the web UI's new-career search so the page is usable before a
    full career exists. Reads team CSVs only (no matches, no copies).
    """
    index = load_index(data_dir)
    marker = _latest_season_marker(index)
    rows: list[dict[str, Any]] = []
    for item in index.get("leagues", []):
        if not _matches_season(item.get("season"), str(item.get("id", "")), marker):
            continue
        pack_id = str(item["id"])
        try:
            teams = load_teams_csv(resolve_pack("league", pack_id, data_dir) / "teams.csv")
        except Exception:
            continue
        league_name = str(item.get("name", pack_id))
        country = str(item.get("country", ""))
        level = int(item.get("level", 1) or 1)
        for team in teams:
            rows.append(
                {
                    "name": team.name,
                    "country": country,
                    "league_id": pack_id,
                    "league_name": league_name,
                    "level": level,
                    "elo": round(float(team.elo)),
                    "logo": ensure_logo("club", team.name),
                }
            )
    rows.sort(key=lambda r: (-int(r["elo"]), str(r["name"])))
    return rows
