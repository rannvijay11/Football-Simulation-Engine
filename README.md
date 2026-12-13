# football-sim

A dependency-free football (soccer) simulation engine: match forecasts, minute-by-minute play-by-play, league seasons, Monte Carlo projections, and knockout cups.

It is written in pure Python 3.10+ with only the standard library, so it runs on a laptop, a server, or a phone without installing numpy, pandas, or scipy.

> This is a statistical simulation model, not a betting product. The output is a probability distribution from the assumptions and data you give it.

---

## Quick start

```bash
cd /storage/emulated/0/Download/football-sim

# List built-in real-team data packs
python3 -m football_sim packs

# List the demo teams
python3 -m football_sim teams

# Use a real league pack (examples)
python3 -m football_sim teams --league epl_2026_27
python3 -m football_sim season --league laliga_2026_27 --sims 500 --seed 42
python3 -m football_sim cup --competition ucl_2026_27 --sims 1000 --seed 42

# Forecast a match, with a 10,000-run Monte Carlo check
python3 -m football_sim match "Northbridge United" "Riverside City"

# Minute-by-minute narrative
python3 -m football_sim play "Northbridge United" "Riverside City" --seed 42

# Simulate one season and 1,000 more for title/relegation odds
python3 -m football_sim season --sims 1000

# Persistent season progression (form/fitness/injuries carry across matches)
python3 -m football_sim season --sims 0 --single --save-state season_state.json
python3 -m football_sim season --sims 200 --state season_state.json

# Knockout cup
python3 -m football_sim cup --sims 1000

# Optional multi-season career: every league promotes/relegates together
python3 -m football_sim career --countries England --seasons 3 --seed 42
python3 -m football_sim career --countries England,Spain --seasons 5 --seed 42 --transfers --state career.json

# Deep Football-Manager-style career game (manager, transfers, tactics, web UI)
python3 -m Game clubs --country England
python3 -m Game new --manager "Alex Morgan" --club Arsenal --seed 2027
python3 -m Game advance --seasons 1
python3 -m Game web --port 8127 --open

# Inspect a squad (player ratings)
python3 -m football_sim squad "Northbridge United"

# Local web UI (opens your browser; Android-friendly)
python3 -m football_sim ui
# or: bash run_ui.sh

# Fit Dixon-Coles ratings from historical results
python3 -m football_sim fit --matches-csv data/matches.csv

# Elo baseline
python3 -m football_sim elo --matches-csv data/matches.csv

# Or use the library directly
python3 examples/quickstart.py
```

On a normal machine the only requirement is Python 3.10 or newer. In this Android environment Python was installed with `pkg install python`.

---

## What each command does

### `ui` / `serve`

Starts a dependency-free local web app with tabs for match forecasts, play-by-play, season projections, and cup simulations.

```bash
python3 -m football_sim ui
# equivalent: python3 -m football_sim serve --open
# Android-safe launcher: bash run_ui.sh
```

Then open `http://127.0.0.1:8000/` if it does not open automatically. The UI can load demo squads or your CSV/model/state files from the Setup panel. Use `--port 8001` to change the port, and `ui --no-open` if you want to open the browser yourself.

### `match`

Computes the exact scoreline distribution from the strength model, then optionally samples it many times.

```bash
python3 -m football_sim match HOME AWAY --sims 10000 --seed 7
```

Output includes:

- expected goals for each side
- home win / draw / away win probabilities
- over 2.5 goals and both-teams-to-score
- most likely scorelines
- an empirical Monte Carlo check

Add `--json` for machine-readable output.

### `play`

Runs the minute-by-minute engine. It generates chances, xG values, shots, goals, scorers, assists, cards, corners, possession, stoppage time, injuries, substitutions, lineups, and man-of-the-match/player ratings (when player data is available).

```bash
python3 -m football_sim play HOME AWAY --seed 42
python3 -m football_sim play HOME AWAY --all-events
```

The expected goal level is calibrated to the same `lambda` values as the fast model, so the narrative and the scoreline model agree on the overall goal rate.

### `season`

Generates a double round-robin schedule, simulates one sample season, then runs many seasons for projections.

```bash
# One league, seeded so runs are reproducible
python3 -m football_sim season --league epl_2026_27 --sims 1000 --seed 42 --top-n 4 --relegation-n 3

# Same seed, more Monte Carlo runs = more stable probabilities
python3 -m football_sim season --league epl_2026_27 --sims 5000 --seed 42 --progress

# Play-by-play + player progression (slower); add --json for machine output
python3 -m football_sim season --league epl_2026_27 --sims 0 --seed 42 --json
```

Output includes:

- a sample league table (points, goal difference, form)
- championship probability
- top-N probability
- relegation probability
- average points, average position, and points standard deviation

Use `--single` for a single round-robin, `--no-table` to skip the sample table.

The sample season uses the play-by-play engine (with squads) while the
projections use the fast scoreline sampler, so their exact tables can differ.
Pass `--seed N` for reproducible output and raise `--sims` (for example
`--sims 5000`) to make probability estimates more stable between runs.

**Speed:** play-by-play progression is roughly 10x slower than the fast
sampler. Add `--fast` for scoreline-only results (~1s per season here). The
web UI now defaults to fast mode with 150 sims; switch to
"Play-by-play + progression" only when you need player form/fitness data.
Responses are gzip-compressed and reused via keep-alive connections.

After updating the code, restart any running UI server (`Ctrl+C`, then
`python3 -m football_sim ui` / `bash run_ui.sh`) — an old process keeps the
previous code in memory.

### `cup`

Single-elimination tournament with byes, extra time, and penalty shootouts.

```bash
python3 -m football_sim cup --sims 1000
python3 -m football_sim cup --teams "A,B,C,D,E,F" --sims 2000
python3 -m football_sim cup --seeded
```

By default the draw is randomized. `--seeded` keeps the supplied order.

### `career`

An optional, Football-Manager-style world that simulates several seasons at
once. Every bundled league is loaded into memory at the same time, so clubs
move between divisions together:

```bash
# Explore the pyramid first (no packs are modified)
python3 -m football_sim career --list

# Three seasons with the English four-tier pyramid
python3 -m football_sim career --countries England --seasons 3 --seed 42

# Several countries, optional transfer windows, saved between runs
python3 -m football_sim career --countries England,Spain,Germany --seasons 10 \
  --seed 42 --transfers --transfer-activity 0.1 --state career.json
```

How it works:

- **Simultaneous promotion/relegation.** After all leagues finish, the bottom
  clubs of each division swap with the top clubs of the division below. The
  last promotion place is decided by a four-team play-off (semi-finals and
  final) involving the next-best clubs.
- **Configurable slots.** England uses 3/3/4 places between its four tiers;
  Spain, Germany, France, and Italy use three between their two tiers. Other
  countries default to three.
- **World Elo scale.** Pack ratings are normalised inside each league, so the
  career shifts every tier below the top down by `TIER_ELO_GAP` (120 Elo).
  Promoted clubs start as underdogs and have to earn their new level; clubs
  relegated from above arrive strong.
- **Reproducible.** The same seed and inputs replay the same career. Save the
  state with `--state`/`--save` and continue later.
- **Temporary transfers (opt-in).** `--transfers` gives every squad
  division-relative player quality in memory, then swaps players between clubs
  in the same division. Each club's Elo moves by the quality difference, so a
  transfer actually changes next season's team strength; every move reports its
  `elo_change`. `--state` stores squads in a separate career JSON file. The
  bundled `data/leagues/*` packs are read-only and never change, so deleting the
  career file restores the original world.

Career mode uses the newest bundled season (currently **2026-27**). The old
2024-25 packs have been removed, so a career always starts from current squads.

The UI has a **Career** tab for the same flow (start, advance seasons, enable
transfers). The career world lives in the server's memory; restarting the
server resets it.

### `Game` — deep Football-Manager-style career

`Game/` is a separate manager-career game built on the same engine. It loads the
2026-27 world (24 leagues, 428 real clubs, real squads), bundles real club and
league crests, and adds the human-manager layer: finances, wages, scouting,
permanent signings and sales, tactics, job offers, inbox, history, fixtures and
a single-page browser UI.

```bash
python3 -m Game new --manager "Alex Morgan" --club Arsenal --seed 2027
python3 -m Game show
python3 -m Game advance --seasons 1
python3 -m Game job --club Chelsea
python3 -m Game web --port 8127 --open
```

Signing a player moves the real player object between clubs, adjusts both
clubs' Elo by the quality difference, and deducts the fee from the transfer
budget. Seasons simulate every bundled league at once, including promotion,
relegation and play-offs. Saves are normal JSON under `Game/saves/` and never
touch `data/`.

See [`Game/README.md`](Game/README.md) for the UI/API, save format, logo asset
pipeline, source attribution and licensing caveats.

### `fit`

Fits a Dixon-Coles style bivariate Poisson model from historical results.

```bash
python3 -m football_sim fit --matches-csv data/matches.csv
python3 -m football_sim fit --league epl_2026_27 --half-life-days 365
python3 -m football_sim fit --league epl_2026_27 --out model.json
```

When the team data includes Elo ratings (the bundled packs and CSV loader
both support an `elo` column), the fit blends its goal-difference estimates
25% of the way towards Elo. That keeps a hot or cold run of a dozen matches
from dominating the ratings. Control it with `--elo-weight`:

```bash
python3 -m football_sim fit --league epl_2026_27 --elo-weight 0      # pure Dixon-Coles
python3 -m football_sim fit --league epl_2026_27 --elo-weight 0.4    # trust Elo more
```

The fitted model records:

- a base goal level (`mu`)
- a home-advantage multiplier
- attack and defense parameters per team
- a low-score correction (`rho`)
- log-likelihood and match count

Use the fitted model for other commands by passing the same `--matches-csv`:

```bash
python3 -m football_sim match "Northbridge United" "Riverside City" --matches-csv data/matches.csv
python3 -m football_sim season --matches-csv data/matches.csv --sims 1000
```

Or save it once and reuse it without refitting:

```bash
python3 -m football_sim fit --matches-csv data/matches.csv --out model.json
python3 -m football_sim season --model model.json --sims 1000
```

### `elo`

A simple Elo baseline, useful as a sanity check or fallback.

```bash
python3 -m football_sim elo --matches-csv data/matches.csv
```

---

## Using your own data

Put three CSV files in a directory, or pass them explicitly.

### `teams.csv`

Required column:

- `name`

Optional columns:

- `attack` — attacking multiplier, `1.0` = league average
- `defense` — goals-conceded multiplier, lower is better, `1.0` = league average
- `elo` — starting Elo rating
- `aliases` — alternate spellings used by other data files, separated by `;` or `|`

```csv
name,attack,defense,elo,aliases
Northbridge United,1.26,0.79,1660,
Riverside City,1.18,0.85,1620,Riverside;Riverside City FC
```

Aliases only affect lookups: the canonical `name` is still the name shown in
tables and match output. This is how a pack can keep one row per club even
when `players.csv` or `matches.csv` uses a longer official name.

### `players.csv` (optional)

Used by the play-by-play engine for lineups, scorer/assist selection, cards, fatigue, injuries, and substitutions.

```csv
team,name,position,finishing,creativity,defense,pace,stamina,discipline,goalkeeping,form,fitness,injured
Northbridge United,Alex Striker,FW,1.45,1.05,0.45,1.10,1.00,0.95,0.20,1.05,1.00,false
Northbridge United,Sam Keeper,GK,0.05,0.20,1.30,0.90,1.00,1.10,1.45,1.00,1.00,false
```

Required: `team`, `name`. Optional: `position` (`GK`,`DF`,`MF`,`FW`), `finishing`, `creativity`, `defense`, `pace`, `stamina`, `discipline`, `goalkeeping`, `form`, `fitness`, `injured`, `minutes`.
Player data is optional; missing squads are auto-filled with generic players.

### `matches.csv`

Used to fit the model.

```csv
date,home,away,home_goals,away_goals
2026-08-15,Northbridge United,Riverside City,2,1
2026-08-16,Kingsport FC,Ashford Rovers,0,0
```

The loader also accepts common aliases such as `home_team`, `away_team`, `home_score`, `away_score`, `hg`, and `ag`. `date` is optional, but it enables time-decay weighting.

### Load a whole directory

```bash
python3 -m football_sim fit --matches-csv data/matches.csv
python3 -m football_sim season --teams-csv data/teams.csv --players-csv data/players.csv
python3 -m football_sim play "Team A" "Team B" --teams-csv data/teams.csv --players-csv data/players.csv
```

When both `--teams-csv` and `--matches-csv` are supplied, the fitted model uses the match data; the team CSV is still used for names, squads, and the season team list.

---

## How the model works

### 1. Attack/defense Poisson model

For a home team `i` and away team `j`:

```
lambda_home = base_goals * attack_i * defense_j * home_advantage
lambda_away = base_goals * attack_j * defense_i
```

This is the default model when you only have team ratings.

### 2. Dixon-Coles fit

When you have historical results, the engine fits:

```
log(lambda_home) = mu + attack_i + defense_j + home_adv
log(lambda_away) = mu + attack_j + defense_i
```

- Parameters are estimated by maximum likelihood with Adam gradient ascent.
- Attack and defense are centred to remove the additive identifiability problem.
- L2 regularization prevents overfitting on small samples.
- `rho` applies the Dixon-Coles low-score correction to 0-0, 1-0, 0-1, and 1-1.
- `--half-life-days` applies exponential time decay so recent matches matter more.

The fit is deterministic given the data and hyperparameters.

### 3. Scoreline matrix

The simulator builds a full joint probability matrix for scorelines from 0-0 to 10-10, applies the low-score correction, normalizes it, and samples from it. The matrix is cached per home/away pairing, which makes season Monte Carlo fast.

### 4. Play-by-play

The minute engine:

- derives chance rates from `lambda / mean_xg`
- samples chance quality from a Beta distribution
- converts each chance with its sampled xG
- adds game-state effects (a trailing team pushes; a leading team sits deeper)
- handles red cards, late-game urgency, stoppage time, corners, fouls, and cards
- selects scorers and assisters by position and player ratings

Because chance rates are divided by the mean xG, the expected goals match the fast model before game-state effects.

### 5. Season, cup and career

- Fixtures use the circle method for balanced round-robin schedules.
- League tables use points, goal difference, goals scored, then name as tie-breakers.
- Season Monte Carlo aggregates title, top-N, relegation, average points, average position, and points standard deviation.
- Cup ties use a single match, then 30 minutes of extra time, then a penalty shootout.
- Career mode keeps every league in memory, updates one world Elo scale, applies promotion/relegation and four-team promotion play-offs, and can run optional same-division transfer windows that adjust club Elo. It writes only to its own JSON state file, never to `data/`.

---

## Accuracy: what matters

The language does not make a football model accurate. These do:

1. **Data quantity and quality.** More matches per team and clean results matter more than model cleverness.
2. **Recency.** Teams change. Use `--half-life-days` so old matches decay.
3. **Balanced schedules.** A proper round-robin avoids opponent-strength bias.
4. **Home advantage.** Fitted from data when available, otherwise a configurable multiplier.
5. **Low-score correction.** Dixon-Coles `rho` captures the empirical excess of 0-0 and 1-1.
6. **xG instead of goals.** Goals are noisy. If you have xG data, fitting on xG will usually be more stable, especially over short samples.
7. **Lineups and availability.** The current model does not know about injuries, suspensions, or rotation.
8. **Calibration checks.** Compare predicted probabilities with observed frequencies over many matches.

### Current limitations

- Single-season commands have no injuries, suspensions, transfers, or squad rotation. Career mode adds simple temporary transfers but still has no wages, contracts, or ageing.
- No in-match tactical changes beyond simple game-state effects.
- No neutral-venue handling in the scoreline model yet.
- Promotion/relegation exists only in career mode; the `season` and `match` commands stay single-league.
- No xG-based fitting yet; it fits on goals.
- No betting odds, by design.

---

## Project layout

```
football-sim/
├── football_sim/
│   ├── cli.py              # command-line interface
│   ├── config.py           # model defaults and calibration constants
│   ├── fixtures.py         # round-robin fixture generation
│   ├── data/
│   │   ├── models.py       # Team, Player, Match, MatchResult, TableRow
│   │   ├── csv_source.py   # CSV loaders
│   │   └── sample.py       # demo teams, squads, and historical results
│   ├── ratings/
│   │   ├── poisson.py      # Poisson maths and scoreline distributions
│   │   ├── models.py       # PoissonModel and DixonColesModel
│   │   └── elo.py          # Elo baseline
│   └── sim/
│       ├── match.py        # fast scoreline simulator
│       ├── playbyplay.py   # minute-by-minute engine
│       ├── season.py       # league table and season Monte Carlo
│       ├── tournament.py   # knockout cup
│       └── career.py       # optional multi-season career world
├── examples/
│   └── quickstart.py       # small library example
├── web.py                   # dependency-free local web UI
├── run_ui.sh                # Android-friendly UI launcher
├── Game/                    # deep manager career game (FM-style UI + assets)
├── tests/                   # 79 unittest cases
├── data/                   # demo CSV data
├── pyproject.toml
└── README.md
```

---

## Tests

```bash
python3 -m unittest discover -s tests -v
```

The suite covers Poisson maths, scoreline normalization, model fitting, Monte Carlo agreement, fixture balance, league tables, play-by-play consistency, CSV loading, cup brackets, the multi-season career (promotion/relegation, play-offs, reproducibility, save/load, and temporary transfers), and the `Game` manager career (dashboard, logos, save/load, transfers, tactics, fixtures, determinism).

---

## Next steps when you have real data

1. Drop your `teams.csv`, `players.csv`, and `matches.csv` into `data/` (or another directory).
2. Run `fit` and check the team strengths and log-likelihood.
3. Try `--half-life-days 365` or `180` if team strength changes quickly.
4. Compare `match` forecasts against a held-out set of results.
5. If you have xG data, the next upgrade is fitting on xG rather than goals.

The built-in `ui` command is already a web frontend backed by the same engine. If you want a custom app later, keep this engine as the backend and call the Python API or the CLI with `--json`.
