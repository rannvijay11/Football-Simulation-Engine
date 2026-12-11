# Game 27 — deep manager career mode

`Game/` is a Football-Manager-style career game built on top of the
`football_sim` engine. It loads the bundled **2026-27** squads, adds a manager
profile, finances, tactics, scouting, transfers, job offers, an inbox and a
browser UI, and simulates full seasons with promotion, relegation and
promotion play-offs across every bundled league.

The bundled `data/` packs are read-only. Everything a career changes (squads,
Elo, results, transfers, budget) lives in memory or in a separate save file
under `Game/saves/`.

> Unofficial fan project. Not affiliated with Sports Interactive, Sega or any
> club or league. "Football Manager" is a trademark of its owners.

---

## Quick start

Requirements: Python 3.10+. No third-party packages are needed at runtime.

```bash
# Explore playable clubs
python3 -m Game clubs --country England
python3 -m Game clubs --search United

# Start a career (saved to Game/saves/career.json by default)
python3 -m Game new --manager "Alex Morgan" --club Arsenal --seed 2027

# Dashboard as JSON
python3 -m Game show

# Play a season (transfers are on by default)
python3 -m Game advance --seasons 1

# Take another job
python3 -m Game job --club Chelsea

# Browser UI
python3 -m Game web --port 8127 --open
# then open http://127.0.0.1:8127
```

`new` and `advance` write the save automatically. Use `--save path.json` on
`new`, `show`, `advance` and `job` to keep multiple careers.

### World size

- 24 leagues in 17 countries.
- 428 real clubs, with multi-tier pyramids in England (4 tiers), Spain,
  Germany, France and Italy (2 tiers each).
- Real 2026-27 squads and player names from the bundled packs.
- Real club crests and league logos bundled locally under `Game/assets/logos`.

### What the manager career adds

- **Dashboard** — club, league, squad average, transfer budget, weekly wage
  bill, squad value, current/projected table, recent results and inbox.
- **Squad** — every player with position, age, overall, value, wage, technical
  attributes, form, fitness and injury state; sell players from here.
- **Scouting and transfers** — search all 428 clubs by name, position and price,
  then sign. A transfer moves the actual player object, changes the club's Elo
  by the player-quality difference, and deducts the fee from the budget.
- **Tactics** — formation and mentality give a small Elo modifier that is
  applied before each simulated season.
- **Job offers** — rival clubs at or above your level appear in the inbox-style
  offers list; accepting one switches your club immediately.
- **Seasons** — one click plays every league, applies promotion/relegation and
  play-offs, records a season report, updates reputation, refreshes job offers
  and autosaves.
- **History** — season-by-season finishes, points, promotions and relegations.
- **Determinism** — the seed is stored in the save, so the same seed and the
  same actions reproduce the same career.

---

## Browser UI

`python3 -m Game web` starts a dependency-free single-page app on
`127.0.0.1:8127` (configurable with `--host`/`--port`).

Pages: Dashboard, Squad, Transfers, Fixtures, League, Inbox. The first launch
opens a "new career" modal with club search. The **Continue** button simulates
the next season and autosaves.

JSON endpoints:

| Method | Path | Purpose |
| --- | --- | --- |
| GET | `/api/state` | Full dashboard state |
| GET | `/api/squad` | Current squad |
| GET | `/api/fixtures` | Current league fixtures |
| GET | `/api/search` | Scout players (`q`, `position`, `max_value`) |
| GET | `/api/clubs` | Club search (`query`) |
| POST | `/api/new` | `{manager, club, seed}` |
| POST | `/api/advance` | `{seasons, transfers}` |
| POST | `/api/sign` | `{player, from_club}` |
| POST | `/api/sell` | `{player}` |
| POST | `/api/tactics` | `{formation, mentality}` |
| POST | `/api/job` | `{club}` |

Static crests and league logos are served from `/assets/logos/...` with browser
caching. The server loads the default save (`Game/saves/career.json`) on start
when it exists.

---

## Save format

A save is a single JSON document:

```json
{
  "type": "fm27_manager_career",
  "version": 1,
  "manager": {"name": "...", "club": "...", "nationality": "...", "reputation": 50},
  "world": {"...": "football_sim Career.to_dict()"},
  "league_names": {"epl_2026_27": "Premier League"},
  "league_logos": {"epl_2026_27": "/assets/logos/leagues/epl-2026-27.png"},
  "club_logos": {"Arsenal": "/assets/logos/clubs/arsenal.png"},
  "inbox": [],
  "job_offers": [],
  "history": [],
  "budget": 140750000,
  "tactics": {"formation": "4-3-3", "mentality": "Balanced"},
  "transfer_log": [],
  "seed": 2027
}
```

The `world` payload is the underlying `football_sim.sim.career.Career` state:
leagues, clubs, squads, Elo ratings and season history. Deleting the save
restores the original bundled world. `Game/saves/*.json` is git-ignored.

---

## Logo assets

Assets are generated once by `Game/tools/build_assets.py` and committed as
plain files. Runtime never downloads anything: the UI only reads
`Game/assets/logos/clubs.json`, `leagues.json` and the local image files.

```bash
python3 Game/tools/build_assets.py
```

The build script needs network access (GitHub + Wikipedia). It resolves by
club name, downloads the best available crest, sniffs the real image format
(PNG/WebP/SVG), and writes the two manifests plus `sources.json` with the exact
source of every file. Re-run it only if the bundled club list changes.

### Sources

| Source | Used for |
| --- | --- |
| [`luukhopman/football-logos`](https://github.com/luukhopman/football-logos) | Top-flight clubs in 17 countries (PNG) |
| [`gmorison-aiio/club_logos`](https://github.com/gmorison-aiio/club_logos) | 2026-27 Premier League and EFL clubs (PNG) |
| [`danielenetpulse/football-club-logos`](https://github.com/danielenetpulse/football-club-logos) | LaLiga Hypermotion clubs (WebP) |
| English Wikipedia infobox images | Remaining 2. Bundesliga / Ligue 2 / Serie B clubs and all league logos |

**Licensing caveat:** club crests and league logos are trademarks and
copyrighted works. The community repositories above do not state a clear
redistribution licence for every file. The assets are bundled for local,
personal, non-commercial use only. Do not redistribute them commercially or as
part of a published product. If you are a rights holder and want an asset
removed, delete the corresponding file and manifest entry.

Attribution and exact URLs are stored in `Game/assets/logos/sources.json`.

---

## Architecture

```
Game/
├── __init__.py
├── __main__.py          # python -m Game
├── cli.py               # clubs / new / show / advance / job / web
├── career.py            # ManagerCareer wrapper (saves, dashboard, transfers)
├── data.py              # loads the 2026-27 Career world + logo maps
├── logos.py             # local crest/logo lookup and manifests
├── web.py               # single-page UI + JSON API + static assets
├── assets/logos/        # bundled crests, league logos, manifests
├── saves/               # career JSON (git-ignored)
└── tools/build_assets.py
```

`Game.career.ManagerCareer` wraps `football_sim.sim.career.Career`, which
already handles multi-league promotion/relegation, play-offs, Elo updates and
optional AI transfer windows. `Game` adds the human-manager layer on top.

---

## Tests

```bash
python3 -m unittest tests.test_game -v
```

Coverage includes dashboard/logo wiring, save-load round trips, season
advancement, signing and selling players, tactic bonuses, fixture completeness,
seed reproducibility, and local-asset coverage for every club and league.

---

## Limitations

- Finances, wages and player values are simplified, deterministic estimates;
  they are not real-world contract data.
- Player ages are derived deterministically from names (the packs do not carry
  birth dates), so they are stable but not real ages.
- No contracts, staff, youth academies, training schedules, injuries beyond the
  engine's existing model, or continental cup competitions in the `Game`
  wrapper.
- AI clubs transfer only through the underlying career engine's same-division
  windows; the human manager uses the scouting screen.
- The web server is intended for local use and has no authentication.
