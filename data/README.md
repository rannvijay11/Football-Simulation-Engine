# Data packs

The bundled packs are the **2026-27** season. Older 2024-25 packs were
removed so career mode always starts from current squads.

- `data/leagues/<league_id>/teams.csv` (+ optional `players.csv`, `matches.csv`)
- `data/competitions/<competition_id>/teams.csv` for cup/team-pool lists
- `data/index.json` lists available packs.

Team CSV columns: `name,attack,defense,elo` (attack/defense optional).
Optional `aliases` column: alternate names used by `players.csv`/`matches.csv`,
separated by `;` or `|`; only the canonical `name` is displayed.
Player CSV columns: `team,name,position,...` (same as engine format).
