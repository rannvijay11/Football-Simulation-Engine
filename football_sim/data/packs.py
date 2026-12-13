from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from .csv_source import build_team_name_map, load_matches_csv, load_teams_csv
from .models import Match, Team

DATA_DIR = Path(__file__).resolve().parents[2] / "data"


def data_dir() -> Path:
    return DATA_DIR


def load_index(base: str | Path | None = None) -> dict[str, Any]:
    root = Path(base) if base else DATA_DIR
    index_path = root / "index.json"
    if not index_path.exists():
        return {"leagues": [], "competitions": []}
    return json.loads(index_path.read_text(encoding="utf-8"))


def resolve_pack(kind: str, name: str, base: str | Path | None = None) -> Path:
    """Resolve a league/competition pack directory.

    `name` can be an id (``epl_2026_27``), a folder name, or a display name.
    """
    root = Path(base) if base else DATA_DIR
    kind_dir = root / ("leagues" if kind == "league" else "competitions")
    if not kind_dir.exists():
        raise FileNotFoundError(f"no {kind} data directory at {kind_dir}")

    raw = name.strip()
    direct = kind_dir / raw
    if direct.exists():
        return direct

    index = load_index(root)
    items = index.get("leagues" if kind == "league" else "competitions", [])
    lowered = raw.lower()
    for item in items:
        if lowered == str(item.get("id", "")).lower() or lowered == str(item.get("name", "")).lower():
            p = kind_dir / str(item["id"])
            if p.exists():
                return p
    # case-insensitive folder match
    for p in kind_dir.iterdir():
        if p.is_dir() and p.name.lower() == lowered:
            return p
    options = ", ".join(sorted(p.name for p in kind_dir.iterdir() if p.is_dir())[:12])
    raise FileNotFoundError(f"unknown {kind} {name!r}. Available: {options}")


def load_pack(
    kind: str,
    name: str,
    base: str | Path | None = None,
    *,
    with_matches: bool = True,
) -> tuple[list[Team], list[Match], dict[str, Any]]:
    pack_dir = resolve_pack(kind, name, base)
    teams_path = pack_dir / "teams.csv"
    if not teams_path.exists():
        raise FileNotFoundError(f"{teams_path} does not exist")
    players_path = pack_dir / "players.csv"
    matches_path = pack_dir / "matches.csv"
    teams = load_teams_csv(teams_path, players_path if players_path.exists() else None)
    matches = (
        load_matches_csv(matches_path, build_team_name_map(teams))
        if with_matches and matches_path.exists()
        else []
    )
    meta: dict[str, Any] = {"id": pack_dir.name, "kind": kind, "path": str(pack_dir)}
    meta_path = pack_dir / "meta.json"
    if meta_path.exists():
        meta.update(json.loads(meta_path.read_text(encoding="utf-8")))
    return teams, matches, meta
