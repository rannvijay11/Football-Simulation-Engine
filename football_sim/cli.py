from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any, Iterable, Sequence

from . import __version__
from .data.csv_source import attach_players, build_team_name_map, load_matches_csv, load_teams_csv
from .data.models import MatchResult, TableRow, Team
from .data.sample import build_sample_teams
from .ratings.elo import EloRatings
from .ratings.models import DixonColesModel, PoissonModel
from .sim.match import MatchForecast, MatchSimulator, SimulationSummary
from .sim.playbyplay import PlayByPlaySimulator
from .sim.season import SeasonResult, SeasonSimulator, TeamProjection
from .sim.tournament import KnockoutSimulator, TournamentResult
from .utils.rng import make_rng

DEFAULT_MATCHES = Path(__file__).resolve().parent.parent / "data" / "matches.csv"


def main(argv: Sequence[str] | None = None) -> int:
    parser = _build_parser()
    args = parser.parse_args(argv)
    try:
        return int(args.func(args))
    except (ValueError, FileNotFoundError, KeyError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="football-sim",
        description="Football (soccer) match, season and cup simulator.",
    )
    parser.add_argument(
        "--version",
        action="version",
        version=f"%(prog)s {__version__} ({__file__})",
    )

    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--league", help="Built-in league pack id/name (e.g. epl_2026_27, laliga_2026_27)")
    common.add_argument("--competition", help="Built-in competition team pool id/name (e.g. ucl_2026_27, uel_2026_27)")
    common.add_argument("--data-dir", help="Base directory containing league/competition data packs")
    common.add_argument("--teams-csv", help="CSV with team ratings (name,attack,defense,elo)")
    common.add_argument("--players-csv", help="CSV with player squads")
    common.add_argument("--matches-csv", help="CSV with historical results; enables Dixon-Coles fitting")
    common.add_argument("--model", help="JSON model produced by the fit command")
    common.add_argument("--state", help="JSON season/team state file (loads progressed player form/fitness/injuries)")
    common.add_argument("--seed", type=int, default=None, help="random seed for reproducible runs")
    common.add_argument(
        "--elo-weight",
        type=float,
        default=0.25,
        help="blend fitted strengths toward team Elo ratings (0 disables, 1 uses Elo only)",
    )

    subparsers = parser.add_subparsers(dest="command", required=True)

    packs_parser = subparsers.add_parser("packs", help="list built-in league/competition data packs")
    packs_parser.add_argument("--data-dir", help="Base directory containing league/competition data packs")
    packs_parser.add_argument("--json", action="store_true")
    packs_parser.set_defaults(func=cmd_packs)

    teams_parser = subparsers.add_parser(
        "teams", parents=[common], help="list teams and ratings"
    )
    teams_parser.add_argument("--json", action="store_true")
    teams_parser.set_defaults(func=cmd_teams)

    squad_parser = subparsers.add_parser(
        "squad", parents=[common], help="show a team's squad/players"
    )
    squad_parser.add_argument("team", nargs="?")
    squad_parser.add_argument("--json", action="store_true")
    squad_parser.set_defaults(func=cmd_squad)

    match_parser = subparsers.add_parser(
        "match", parents=[common], help="forecast and simulate one match"
    )
    match_parser.add_argument("home", nargs="?")
    match_parser.add_argument("away", nargs="?")
    match_parser.add_argument("--sims", type=int, default=10000, help="Monte Carlo runs (0 disables)")
    match_parser.add_argument("--json", action="store_true")
    match_parser.set_defaults(func=cmd_match)

    play_parser = subparsers.add_parser(
        "play", parents=[common], help="minute-by-minute match simulation"
    )
    play_parser.add_argument("home", nargs="?")
    play_parser.add_argument("away", nargs="?")
    play_parser.add_argument("--all-events", action="store_true", help="show shots and corners too")
    play_parser.add_argument("--json", action="store_true")
    play_parser.set_defaults(func=cmd_play)

    season_parser = subparsers.add_parser(
        "season", parents=[common], help="simulate a league season and title probabilities"
    )
    season_parser.add_argument("--sims", type=int, default=1000, help="seasons to simulate (0 = one season)")
    season_parser.add_argument("--top-n", type=int, default=4, help="size of the top group")
    season_parser.add_argument("--relegation-n", type=int, default=3, help="size of the relegation group")
    season_parser.add_argument("--single", action="store_true", help="single round-robin instead of double")
    season_parser.add_argument("--no-table", action="store_true", help="skip the sample season table")
    season_parser.add_argument("--progress", action="store_true", help="show Monte Carlo progress")
    season_parser.add_argument("--fast", action="store_true", help="use fast scoreline simulation (no player progression)")
    season_parser.add_argument("--save-state", help="save season result + player progression to JSON")
    season_parser.add_argument("--json", action="store_true")
    season_parser.set_defaults(func=cmd_season)

    career_parser = subparsers.add_parser(
        "career",
        help="multi-season career: every league promotes and relegates together",
    )
    career_parser.add_argument("--data-dir", help="Base directory containing league/competition data packs")
    career_parser.add_argument(
        "--countries",
        help="comma-separated countries (default: every current-season league pack)",
    )
    career_parser.add_argument("--seasons", type=int, default=1, help="seasons to simulate (default 1)")
    career_parser.add_argument("--seed", type=int, default=None, help="random seed for reproducible careers")
    career_parser.add_argument("--transfers", action="store_true", help="enable optional transfer windows")
    career_parser.add_argument(
        "--transfer-activity",
        type=float,
        default=0.10,
        help="share of clubs involved in a transfer window (0-1, default 0.10)",
    )
    career_parser.add_argument(
        "--state",
        help="career JSON state: load it if it exists, then update it in place",
    )
    career_parser.add_argument("--save", help="write the career JSON state here after each season")
    career_parser.add_argument("--list", action="store_true", help="list the bundled career pyramid and exit")
    career_parser.add_argument("--json", action="store_true")
    career_parser.set_defaults(func=cmd_career)

    cup_parser = subparsers.add_parser(
        "cup", parents=[common], help="simulate a knockout cup"
    )
    cup_parser.add_argument("--teams", help="comma-separated team names (default: all loaded teams)")
    cup_parser.add_argument("--sims", type=int, default=1000, help="tournaments to simulate (0 disables)")
    cup_parser.add_argument("--seeded", action="store_true", help="keep the given order instead of a random draw")
    cup_parser.add_argument("--json", action="store_true")
    cup_parser.set_defaults(func=cmd_cup)

    fit_parser = subparsers.add_parser(
        "fit", parents=[common], help="fit Dixon-Coles ratings from historical results"
    )
    fit_parser.add_argument("--regularization", type=float, default=0.01)
    fit_parser.add_argument("--iterations", type=int, default=1000)
    fit_parser.add_argument("--half-life-days", type=float, default=None)
    fit_parser.add_argument("--out", help="write the fitted model to a JSON file")
    fit_parser.add_argument("--json", action="store_true")
    fit_parser.set_defaults(func=cmd_fit)

    elo_parser = subparsers.add_parser(
        "elo", parents=[common], help="compute an Elo baseline from historical results"
    )
    elo_parser.add_argument("--json", action="store_true")
    elo_parser.set_defaults(func=cmd_elo)

    serve_parser = subparsers.add_parser(
        "serve", help="start local web UI for interactive simulations"
    )
    serve_parser.add_argument("--host", default="127.0.0.1")
    serve_parser.add_argument("--port", type=int, default=8000)
    serve_parser.add_argument("--open", action="store_true", help="open the UI in a browser (uses xdg-open on Android)")
    serve_parser.set_defaults(func=cmd_serve)

    ui_parser = subparsers.add_parser(
        "ui", help="start local web UI and open it in the browser"
    )
    ui_parser.add_argument("--host", default="127.0.0.1")
    ui_parser.add_argument("--port", type=int, default=8000)
    ui_parser.add_argument("--no-open", action="store_true", help="do not open a browser automatically")
    ui_parser.set_defaults(func=cmd_ui)

    return parser


def cmd_packs(args: argparse.Namespace) -> int:
    from .data.packs import load_index
    idx = load_index(getattr(args, 'data_dir', None))
    if args.json:
        print(json.dumps(idx, indent=2))
        return 0
    leagues = idx.get('leagues', [])
    comps = idx.get('competitions', [])
    if leagues:
        print('Leagues')
        rows = [[l.get('id',''), l.get('name',''), l.get('country','') or '', l.get('level','') or '', l.get('teams','')] for l in leagues]
        print(_format_table(['ID','Name','Country','Level','Teams'], rows, right={3,4}))
        print()
    if comps:
        print('Competitions')
        rows = [[c.get('id',''), c.get('name',''), c.get('teams','')] for c in comps]
        print(_format_table(['ID','Name','Teams'], rows, right={2}))
    return 0


def cmd_teams(args: argparse.Namespace) -> int:
    teams = _load_teams(args)
    if args.json:
        print(
            json.dumps(
                [
                    {
                        "name": team.name,
                        "attack": team.attack,
                        "defense": team.defense,
                        "elo": team.elo,
                        "squad_size": len(team.players),
                    }
                    for team in teams
                ],
                indent=2,
            )
        )
        return 0

    rows = [
        [
            team.name,
            f"{team.attack:.2f}",
            f"{team.defense:.2f}",
            f"{team.elo:.0f}",
            len(team.players),
        ]
        for team in teams
    ]
    print(_format_table(["Team", "Attack", "Defense", "Elo", "Squad"], rows, right={1, 2, 3, 4}))
    print()
    print("Attack: higher is better.  Defense: lower is better (goals-conceded multiplier).")
    return 0


def cmd_match(args: argparse.Namespace) -> int:
    teams = _load_teams(args)
    model, _ = _build_model(args, teams)
    simulator = MatchSimulator(model, rng=make_rng(args.seed))
    home, away = _resolve_two_teams(args, teams, model)

    forecast = simulator.forecast(home, away)
    summary = simulator.simulate_many(home, away, args.sims) if args.sims > 0 else None

    if args.json:
        payload: dict[str, Any] = {"forecast": forecast.as_dict()}
        if summary is not None:
            payload["monte_carlo"] = summary.as_dict()
        print(json.dumps(payload, indent=2))
        return 0

    _print_forecast(forecast)
    if summary is not None:
        print()
        _print_monte_carlo(summary)
    return 0


def cmd_play(args: argparse.Namespace) -> int:
    teams = _load_teams(args)
    model, matches = _build_model(args, teams)
    home, away = _resolve_two_teams(args, teams, model)
    team_map = {team.name: team for team in teams}

    # If the model was fitted on a different club list, create lightweight
    # placeholders so the play-by-play engine can still run.
    names = model.teams if isinstance(model, DixonColesModel) else list(team_map)
    for name in names:
        team_map.setdefault(name, Team(name=name))

    result = PlayByPlaySimulator(model, team_map, rng=make_rng(args.seed)).simulate(
        home, away
    )
    if args.json:
        print(json.dumps(_match_result_dict(result), indent=2))
        return 0

    _print_play(result, all_events=args.all_events)
    return 0


def cmd_season(args: argparse.Namespace) -> int:
    teams = _load_teams(args)
    model, _ = _build_model(args, teams)
    names = _season_team_names(args, teams, model)
    selected = [t for t in teams if t.name in set(names)]
    if len(selected) != len(names):
        by_name = {t.name:t for t in teams}
        selected = [by_name.get(n, Team(name=n)) for n in names]

    rng = make_rng(args.seed)
    simulator = SeasonSimulator(model, selected, rng=rng, double=not args.single)
    sample_result = simulator.simulate(include_results=False, use_playbyplay=not args.fast)

    projections: list[TeamProjection] = []
    if args.sims > 0:
        progress = _progress_printer if args.progress else None
        top_n = min(args.top_n, len(names))
        relegation_n = min(args.relegation_n, max(0, len(names) - top_n))
        projections = simulator.monte_carlo(
            args.sims,
            top_n=top_n,
            relegation_n=relegation_n,
            progress=progress,
        )

    if args.save_state:
        _save_season_state(args.save_state, sample_result)

    if args.json:
        payload = {
            "sample_season": sample_result.as_dict(),
            "projections": [projection.as_dict() for projection in projections],
            "simulations": args.sims,
        }
        if args.save_state:
            payload["saved_state"] = args.save_state
        print(json.dumps(payload, indent=2))
        return 0

    if not args.no_table:
        print(f"Sample season ({len(names)} teams, {'double' if not args.single else 'single'} round-robin)")
        print()
        _print_season_table(sample_result)
        print()
        _print_player_leaders(sample_result)
        print()

    if projections:
        print(f"Projections over {args.sims:,} simulated seasons")
        print()
        _print_projections(projections)
    else:
        print("Set --sims to a positive number for title/relegation probabilities.")
    if args.save_state:
        print()
        print(f"Saved season state to {args.save_state}")
    return 0


def cmd_career(args: argparse.Namespace) -> int:
    from .data.packs import load_index
    from .sim.career import Career, _latest_season_marker, _matches_season

    if args.list:
        index = load_index(args.data_dir)
        items = index.get("leagues", [])
        marker = _latest_season_marker(index)
        rows = [
            [
                item.get("country", "") or "",
                item.get("level", "") or "",
                item.get("id", ""),
                item.get("name", ""),
                item.get("teams", ""),
            ]
            for item in items
            if _matches_season(item.get("season"), str(item.get("id", "")), marker)
        ]
        rows.sort(key=lambda row: (str(row[0]), int(row[1] or 0), str(row[2])))
        if marker.isdigit():
            label = f"{marker}-{str(int(marker) + 1)[-2:]}"
            print(f"Career pyramid ({label} packs)")
        else:
            print("Career pyramid (current-season packs)")
        print()
        print(_format_table(["Country", "Level", "ID", "League", "Teams"], rows, right={1, 4}))
        print()
        print("Use --countries England,Spain to limit a career; omit it for the whole world.")
        return 0

    rng = make_rng(args.seed)
    state_path = Path(args.state) if args.state else None
    if state_path and state_path.exists():
        career = Career.load(state_path, rng=rng)
    else:
        countries = [c.strip() for c in (args.countries or "").split(",") if c.strip()]
        career = Career.from_packs(
            countries=countries or None,
            data_dir=args.data_dir,
            rng=rng,
        )

    save_path = Path(args.save) if args.save else state_path
    seasons = max(0, int(args.seasons))
    records: list[dict[str, Any]] = []
    for _ in range(seasons):
        records.append(
            career.play_season(
                transfers=bool(args.transfers),
                transfer_activity=float(args.transfer_activity),
            )
        )
        # Save after every season so an interrupted career keeps its progress.
        if save_path:
            career.save(save_path)

    if args.json:
        payload: dict[str, Any] = {"world": career.summary(), "seasons": records}
        if save_path:
            payload["saved_state"] = str(save_path)
        print(json.dumps(payload, indent=2))
        return 0

    _print_career_world(career.summary())
    for record in records:
        print()
        _print_career_season(record)
    if save_path:
        print()
        print(f"Saved career state to {save_path} (bundled data packs were not modified).")
    return 0


def _print_career_world(summary: dict[str, Any]) -> None:
    leagues = summary.get("leagues", [])
    tiers: dict[str, int] = {}
    for league in leagues:
        tiers[league["country"]] = tiers.get(league["country"], 0) + 1
    pyramids = [country for country, count in tiers.items() if count > 1]
    print(
        f"Career {summary.get('season', '')}: {len(leagues)} leagues, "
        f"{summary.get('teams', 0)} clubs, {len(tiers)} countries"
    )
    if pyramids:
        print("Multi-tier pyramids: " + ", ".join(sorted(pyramids)))
    print()
    rows = [
        [league["country"], league["level"], league["name"], league["teams"]]
        for league in leagues
    ]
    print(_format_table(["Country", "Level", "League", "Teams"], rows, right={1, 3}))


def _print_career_season(record: dict[str, Any]) -> None:
    print(f"Season {record.get('season', '')}")
    rows = []
    for league in record.get("leagues", []):
        champion = league.get("champion", "")
        points = next(
            (row.get("points", 0) for row in league.get("table", []) if row.get("team") == champion),
            0,
        )
        rows.append([league.get("country", ""), league.get("level", ""), league.get("name", ""), champion, points])
    print(_format_table(["Country", "Level", "League", "Champion", "Pts"], rows, right={1, 4}))

    moves = record.get("promotions") or []
    if moves:
        print()
        print("Promotion & relegation")
        for move in moves:
            promoted = ", ".join(move.get("promoted", [])) or "-"
            relegated = ", ".join(move.get("relegated", [])) or "-"
            play = ""
            if move.get("playoff_winner"):
                play = f" (play-off: {move['playoff_winner']})"
            print(
                f"  {move.get('country', '')}: {move.get('lower_name', '')} -> "
                f"{move.get('upper_name', '')}: up {promoted}{play}; down {relegated}"
            )

    transfers = record.get("transfers") or []
    if transfers:
        print()
        print(f"Transfers: {len(transfers)} moves")
        for transfer in transfers[:10]:
            elo = transfer.get("elo_change")
            impact = f" [{transfer.get('to', '')} {elo:+.1f} Elo]" if elo is not None else ""
            print(
                f"  {transfer.get('player', '')} ({transfer.get('position', '')}): "
                f"{transfer.get('from', '')} -> {transfer.get('to', '')}{impact}"
            )
        if len(transfers) > 10:
            print(f"  ... {len(transfers) - 10} more")
    elif record.get("transfers") is not None:
        print()
        print("Transfers: none")


def cmd_cup(args: argparse.Namespace) -> int:
    teams = _load_teams(args)
    model, _ = _build_model(args, teams)

    if args.teams:
        names = [name.strip() for name in args.teams.split(",") if name.strip()]
    else:
        names = _season_team_names(args, teams, model)

    if len(names) < 2:
        raise ValueError("a cup needs at least two teams")

    rng = make_rng(args.seed)
    simulator = KnockoutSimulator(model, rng=rng)
    result = simulator.simulate(names, randomize=not args.seeded)

    probabilities: list[dict[str, Any]] = []
    if args.sims > 0:
        probabilities = simulator.champion_probabilities(
            names, args.sims, randomize=not args.seeded
        )

    if args.json:
        payload = {"tournament": result.as_dict()}
        if probabilities:
            payload["champion_probabilities"] = probabilities
        print(json.dumps(payload, indent=2))
        return 0

    _print_cup(result)
    if probabilities:
        print()
        print(f"Champion probabilities over {args.sims:,} tournaments")
        print()
        rows = [
            [
                row["team"],
                _pct(row["champion_probability"]),
                row["wins"],
            ]
            for row in probabilities
        ]
        print(_format_table(["Team", "Champion", "Wins"], rows, right={1, 2}))
    return 0


def cmd_serve(args: argparse.Namespace) -> int:
    from .web import serve
    serve(host=args.host, port=args.port, open_browser=args.open)
    return 0


def cmd_ui(args: argparse.Namespace) -> int:
    from .web import serve
    serve(host=args.host, port=args.port, open_browser=not args.no_open)
    return 0


def cmd_fit(args: argparse.Namespace) -> int:
    elo: dict[str, float] | None = None
    if getattr(args, "league", None) or getattr(args, "competition", None) or getattr(args, "teams_csv", None):
        teams = _load_teams(args)
        elo = {team.name: team.elo for team in teams}

    matches_path = args.matches_csv or str(DEFAULT_MATCHES)
    matches = load_matches_csv(matches_path)
    if not matches:
        raise ValueError(f"no matches found in {matches_path}")

    model = DixonColesModel.fit(
        matches,
        regularization=args.regularization,
        iterations=args.iterations,
        half_life_days=args.half_life_days,
        elo=elo,
        elo_weight=getattr(args, "elo_weight", 0.25),
    )

    if args.out:
        Path(args.out).write_text(json.dumps(model.to_dict(), indent=2), encoding="utf-8")

    if args.json:
        payload = model.to_dict()
        payload["team_strengths"] = model.team_strengths()
        print(json.dumps(payload, indent=2))
        return 0

    _print_fit(model, matches_path, len(matches))
    if args.out:
        print()
        print(f"Saved model to {args.out}")
    return 0


def cmd_elo(args: argparse.Namespace) -> int:
    matches_path = args.matches_csv or str(DEFAULT_MATCHES)
    matches = load_matches_csv(matches_path)
    if not matches:
        raise ValueError(f"no matches found in {matches_path}")

    ratings = EloRatings.from_matches(matches)
    if args.json:
        print(json.dumps(ratings.as_dict(), indent=2))
        return 0

    rows = [[team, f"{rating:.0f}"] for team, rating in ratings.as_dict().items()]
    print(_format_table(["Team", "Elo"], rows, right={1}))
    return 0


def cmd_squad(args: argparse.Namespace) -> int:
    teams = _load_teams(args)
    model, _ = _build_model(args, teams)
    names = _season_team_names(args, teams, model)
    if args.team:
        team_name = _resolve_team_name(args.team, names)
    elif sys.stdin.isatty():
        print("Select team:")
        for i, name in enumerate(names, start=1):
            print(f"  {i:>2}. {name}")
        team_name = _prompt_team("Team", names)
    else:
        team_name = names[0]
    by_name = {team.name: team for team in teams}
    team = by_name.get(team_name)
    if team is None:
        team = Team(name=team_name)
    if args.json:
        print(json.dumps({
            "team": team.name,
            "players": [
                {
                    "name": p.name,
                    "position": p.position,
                    "finishing": p.finishing,
                    "creativity": p.creativity,
                    "defense": p.defense,
                    "pace": p.pace,
                    "stamina": p.stamina,
                    "discipline": p.discipline,
                    "goalkeeping": p.goalkeeping,
                    "form": p.form,
                    "fitness": p.fitness,
                    "injured": p.injured,
                    "overall": round(p.overall, 2),
                }
                for p in team.players
            ],
        }, indent=2))
        return 0

    if not team.players:
        print(f"{team.name}: no player data loaded (using generic players in play-by-play).")
        return 0

    rows = []
    for p in sorted(team.players, key=lambda x: ({"GK":0,"DF":1,"MF":2,"FW":3}.get(x.position,9), -x.overall, x.name)):
        rows.append([p.name, p.position, f"{p.overall:.2f}", f"{p.finishing:.2f}", f"{p.creativity:.2f}", f"{p.defense:.2f}", f"{p.pace:.2f}", f"{p.stamina:.2f}", f"{p.fitness:.2f}", "yes" if p.injured else ""])
    print(f"{team.name} squad")
    print()
    print(_format_table(["Name","Pos","Ovr","Fin","Cre","Def","Pac","Sta","Fit","Inj"], rows, right={2,3,4,5,6,7,8}))
    return 0


def _load_teams(args: argparse.Namespace) -> list[Team]:
    teams: list[Team]
    league = getattr(args, "league", None)
    competition = getattr(args, "competition", None)
    data_dir = getattr(args, "data_dir", None)
    if league and competition:
        raise ValueError("choose either --league or --competition, not both")
    if league:
        from .data.packs import load_pack
        teams, _matches, meta = load_pack("league", league, data_dir)
        setattr(args, "_pack_meta", meta)
        setattr(args, "_pack_matches", _matches)
        if not getattr(args, "matches_csv", None):
            from .data.packs import resolve_pack
            p = resolve_pack("league", league, data_dir) / "matches.csv"
            if p.exists():
                args.matches_csv = str(p)
    elif competition:
        from .data.packs import load_pack
        teams, _matches, meta = load_pack("competition", competition, data_dir)
        setattr(args, "_pack_meta", meta)
        setattr(args, "_pack_matches", _matches)
        if not getattr(args, "matches_csv", None):
            from .data.packs import resolve_pack
            p = resolve_pack("competition", competition, data_dir) / "matches.csv"
            if p.exists():
                args.matches_csv = str(p)
    elif args.teams_csv:
        teams_path = Path(args.teams_csv)
        players_path = args.players_csv
        if not players_path:
            candidate = teams_path.with_name("players.csv")
            if candidate.exists():
                players_path = str(candidate)
        teams = load_teams_csv(args.teams_csv, players_path)
    else:
        teams = build_sample_teams()
        if args.players_csv:
            from .data.csv_source import load_players_csv

            squads = load_players_csv(args.players_csv)
            attach_players(teams, squads)

    # Optional player overlay for pack/csv sources.
    if (league or competition or args.teams_csv) and args.players_csv:
        from .data.csv_source import load_players_csv
        squads = load_players_csv(args.players_csv)
        attach_players(teams, squads)

    if getattr(args, "state", None):
        teams = _apply_state_file(teams, args.state)
    return teams


def _build_model(
    args: argparse.Namespace,
    teams: Sequence[Team],
) -> tuple[PoissonModel | DixonColesModel, list]:
    if args.model:
        payload = json.loads(Path(args.model).read_text(encoding="utf-8"))
        return DixonColesModel.from_dict(payload), []

    matches = []
    if args.matches_csv:
        matches = load_matches_csv(args.matches_csv, build_team_name_map(teams))
    if not matches:
        return PoissonModel({team.name: team for team in teams}), []

    model = DixonColesModel.fit(
        matches,
        regularization=getattr(args, "regularization", 0.01),
        iterations=getattr(args, "iterations", 1000),
        half_life_days=getattr(args, "half_life_days", None),
        elo={team.name: team.elo for team in teams},
        elo_weight=getattr(args, "elo_weight", 0.25),
    )
    return model, matches


def _season_team_names(
    args: argparse.Namespace,
    teams: Sequence[Team],
    model: PoissonModel | DixonColesModel,
) -> list[str]:
    if args.teams_csv:
        return [team.name for team in teams]
    if isinstance(model, DixonColesModel):
        return list(model.teams)
    return [team.name for team in teams]


def _resolve_two_teams(
    args: argparse.Namespace,
    teams: Sequence[Team],
    model: PoissonModel | DixonColesModel,
) -> tuple[str, str]:
    names = _season_team_names(args, teams, model)
    home = getattr(args, "home", None)
    away = getattr(args, "away", None)
    if home and away:
        return _resolve_team_name(home, names), _resolve_team_name(away, names)

    # Interactive-friendly fallback (also used when args omitted).
    if not sys.stdin.isatty():
        # non-interactive: pick a sensible default matchup
        if len(names) >= 2:
            return names[0], names[1]
        raise ValueError("two teams are required")

    print("Select teams (enter number or name).")
    for i, name in enumerate(names, start=1):
        print(f"  {i:>2}. {name}")
    home = _prompt_team("Home team", names)
    away = _prompt_team("Away team", names, exclude={home})
    return home, away


def _prompt_team(prompt: str, names: Sequence[str], exclude: set[str] | None = None) -> str:
    exclude = exclude or set()
    while True:
        try:
            raw = input(f"{prompt}: ").strip()
        except EOFError:
            raw = ""
        if not raw:
            for name in names:
                if name not in exclude:
                    print(f"  -> {name}")
                    return name
            raise ValueError("no available team choices")
        try:
            return _resolve_team_name(raw, names, exclude=exclude)
        except ValueError as exc:
            print(f"  {exc}")


def _resolve_team_name(name: str, names: Sequence[str], exclude: set[str] | None = None) -> str:
    exclude = exclude or set()
    raw = name.strip()
    if raw.isdigit():
        idx = int(raw) - 1
        if 0 <= idx < len(names):
            candidate = names[idx]
            if candidate in exclude:
                raise ValueError(f"{candidate!r} is already selected")
            return candidate
    lowered = raw.lower()
    exact = [n for n in names if n.lower() == lowered and n not in exclude]
    if len(exact) == 1:
        return exact[0]
    partial = [n for n in names if lowered and lowered in n.lower() and n not in exclude]
    if len(partial) == 1:
        return partial[0]
    if len(partial) > 1:
        options = ", ".join(partial[:5])
        raise ValueError(f"ambiguous team {name!r}; matches: {options}")
    # simple suggestion
    suggestion = _closest_name(raw, [n for n in names if n not in exclude])
    if suggestion:
        raise ValueError(f"unknown team {name!r}. Did you mean {suggestion!r}?")
    raise ValueError(f"unknown team {name!r}")


def _closest_name(name: str, names: Sequence[str]) -> str | None:
    import difflib
    matches = difflib.get_close_matches(name, list(names), n=1, cutoff=0.45)
    return matches[0] if matches else None


def _print_forecast(forecast: MatchForecast) -> None:
    print(f"{forecast.home} vs {forecast.away}")
    print()
    print(
        f"Expected goals: {forecast.home} {forecast.expected_home_goals:.2f} "
        f"- {forecast.expected_away_goals:.2f} {forecast.away}"
    )
    print(
        f"Home win {_pct(forecast.home_win)}   Draw {_pct(forecast.draw)}   "
        f"Away win {_pct(forecast.away_win)}"
    )
    print(f"Over 2.5 goals {_pct(forecast.over_2_5)}   Both teams score {_pct(forecast.both_teams_score)}")
    print()
    rows = [[score, _pct(probability)] for score, probability in forecast.top_scorelines]
    print("Most likely scorelines")
    print(_format_table(["Score", "Probability"], rows, right={0, 1}))


def _print_monte_carlo(summary: SimulationSummary) -> None:
    print(f"Monte Carlo check ({summary.n:,} simulations)")
    print(
        f"Home win {_pct(summary.home_win_probability)}   Draw {_pct(summary.draw_probability)}   "
        f"Away win {_pct(summary.away_win_probability)}"
    )
    print(
        f"Average goals: {summary.average_home_goals:.2f} - {summary.average_away_goals:.2f}   "
        f"Over 2.5 {_pct(summary.over_2_5 / summary.n)}   BTTS {_pct(summary.both_teams_score / summary.n)}"
    )


def _print_play(result: MatchResult, all_events: bool = False) -> None:
    print(f"{result.home} {result.home_goals}-{result.away_goals} {result.away}")
    print()

    stats = result.stats
    home, away = result.home, result.away
    rows = [
        ["Possession", f"{stats['possession'][home]:.1f}%", f"{stats['possession'][away]:.1f}%"],
        ["Shots", stats["shots"][home], stats["shots"][away]],
        ["On target", stats["shots_on_target"][home], stats["shots_on_target"][away]],
        ["xG", f"{stats['xg'][home]:.2f}", f"{stats['xg'][away]:.2f}"],
        ["Corners", stats["corners"][home], stats["corners"][away]],
        ["Fouls", stats["fouls"][home], stats["fouls"][away]],
        ["Yellow cards", stats["yellow_cards"][home], stats["yellow_cards"][away]],
        ["Red cards", stats["red_cards"][home], stats["red_cards"][away]],
        ["Subs", stats.get("substitutions", {}).get(home, 0), stats.get("substitutions", {}).get(away, 0)],
        ["Injuries", stats.get("injuries", {}).get(home, 0), stats.get("injuries", {}).get(away, 0)],
    ]
    print(_format_table(["Stat", home, away], rows, right={1, 2}))

    motm = stats.get("man_of_the_match")
    if motm:
        print()
        print(f"Man of the match: {motm['name']} ({motm['team']}, {motm['position']}) rating {motm['rating']:.1f}")

    for team in (home, away):
        lineup = stats.get("lineups", {}).get(team, [])
        if lineup:
            starters = [p for p in lineup if p.get("started")]
            bench_used = [p for p in lineup if not p.get("started") and p.get("minutes", 0) > 0]
            print()
            print(f"{team} lineup")
            if starters:
                print("  " + ", ".join(f"{p['name']} ({p['position']})" for p in starters))
            if bench_used:
                print("  Bench used: " + ", ".join(f"{p['name']} ({p['position']})" for p in bench_used))

        players = stats.get("players", {}).get(team, [])
        notable = [p for p in players if p.get("goals") or p.get("assists") or p.get("yellow_cards") or p.get("red_cards") or p.get("injured") or p.get("rating", 0) >= 7.5]
        if notable:
            rows = [[p['name'], p['position'], p['minutes'], p['goals'], p['assists'], p['yellow_cards'], p['red_cards'], f"{p['rating']:.1f}"] for p in notable[:8]]
            print(_format_table(["Player", "Pos", "Min", "G", "A", "YC", "RC", "Rat"], rows, right={2,3,4,5,6,7}))

    print()
    if all_events:
        events = result.events
    else:
        interesting = {"goal", "red_card", "yellow_card", "half_time", "full_time", "injury", "substitution", "stoppage_time"}
        events = [
            event
            for event in result.events
            if event.kind in interesting or (event.kind == "shot" and event.detail == "Big chance")
        ]

    print("Events")
    if not events:
        print("  (no notable events)")
    for event in events:
        player = f" {event.player}" if event.player else ""
        detail = f" — {event.detail}" if event.detail else ""
        xg_text = f" (xG {event.xg:.2f})" if event.kind == "goal" and event.xg is not None else ""
        print(f"{event.minute:>3}'  {event.team:<24} {event.kind:<12}{player}{xg_text}{detail}")


def _print_season_table(result: SeasonResult) -> None:
    rows = [
        [
            position,
            row.team,
            row.played,
            row.won,
            row.drawn,
            row.lost,
            row.goals_for,
            row.goals_against,
            row.goal_difference,
            row.points,
            "".join(row.form),
        ]
        for position, row in enumerate(result.table, start=1)
    ]
    print(
        _format_table(
            ["#", "Team", "P", "W", "D", "L", "GF", "GA", "GD", "Pts", "Form"],
            rows,
            right={0, 2, 3, 4, 5, 6, 7, 8, 9},
        )
    )
    print()
    print(f"Champion: {result.champion}")


def _print_projections(projections: Iterable[TeamProjection]) -> None:
    rows = [
        [
            position,
            projection.team,
            _pct(projection.title_probability),
            _pct(projection.top_n_probability),
            _pct(projection.relegation_probability),
            f"{projection.average_points:.1f}",
            f"{projection.average_position:.1f}",
            f"{projection.points_std:.1f}",
        ]
        for position, projection in enumerate(projections, start=1)
    ]
    print(
        _format_table(
            ["#", "Team", "Title", "Top N", "Releg", "Avg Pts", "Avg Pos", "Pts SD"],
            rows,
            right={0, 2, 3, 4, 5, 6, 7},
        )
    )


def _print_cup(result: TournamentResult) -> None:
    for round_ in result.rounds:
        print(round_.name)
        for tie in round_.ties:
            print(f"  {tie.scoreline}")
        print()
    print(f"Champion: {result.champion}")


def _print_fit(model: DixonColesModel, source: str, n_matches: int) -> None:
    print(f"Fitted Dixon-Coles model from {n_matches} matches ({source})")
    print()
    print(f"Base expected goals (exp(mu)): {2.718281828459045 ** model.mu:.3f} per team")
    print(f"Home advantage multiplier: {2.718281828459045 ** model.home_adv:.3f}")
    print(f"Low-score correction (rho): {model.rho:+.3f}")
    print(f"Log-likelihood: {model.log_likelihood:.2f}")
    print()

    rows = [
        [
            row["team"],
            f"{row['attack']:+.3f}",
            f"{row['defense']:+.3f}",
            f"{row['attack_multiplier']:.2f}",
            f"{row['defense_weakness']:.2f}",
        ]
        for row in model.team_strengths()
    ]
    print(
        _format_table(
            ["Team", "Attack", "Defense", "Attack x", "Defense x"],
            rows,
            right={1, 2, 3, 4},
        )
    )
    print()
    print("Attack x: >1 is above average.  Defense x: <1 concedes fewer goals than average.")


def _print_player_leaders(result: SeasonResult) -> None:
    stats = result.player_stats
    if not stats:
        return
    top_scorers = sorted(stats, key=lambda p: (-p.goals, -p.assists, p.minutes))[:10]
    top_assists = sorted(stats, key=lambda p: (-p.assists, -p.goals, p.minutes))[:10]
    top_rated = sorted([p for p in stats if p.avg_rating_count > 0], key=lambda p: (-p.average_rating, -p.minutes))[:10]
    if top_scorers and top_scorers[0].goals > 0:
        rows = [[p.name, p.team, p.goals, p.assists, p.minutes] for p in top_scorers if p.goals > 0][:10]
        print("Top scorers")
        print(_format_table(["Player", "Team", "G", "A", "Min"], rows, right={2,3,4}))
        print()
    if top_assists and top_assists[0].assists > 0:
        rows = [[p.name, p.team, p.assists, p.goals, p.minutes] for p in top_assists if p.assists > 0][:10]
        print("Top assists")
        print(_format_table(["Player", "Team", "A", "G", "Min"], rows, right={2,3,4}))
        print()
    if top_rated:
        rows = [[p.name, p.team, f"{p.average_rating:.2f}", p.appearances, p.minutes, f"{p.form:.2f}", f"{p.fitness:.2f}"] for p in top_rated]
        print("Top rated (season progression)")
        print(_format_table(["Player", "Team", "Rat", "Apps", "Min", "Form", "Fit"], rows, right={2,3,4,5,6}))


def _save_season_state(path: str | Path, result: SeasonResult) -> None:
    payload = {
        "type": "season_state",
        "teams": [
            {
                "name": team.name,
                "attack": team.attack,
                "defense": team.defense,
                "elo": team.elo,
                "players": [
                    {
                        "name": p.name,
                        "position": p.position,
                        "finishing": p.finishing,
                        "creativity": p.creativity,
                        "defense": p.defense,
                        "pace": p.pace,
                        "stamina": p.stamina,
                        "discipline": p.discipline,
                        "goalkeeping": p.goalkeeping,
                        "form": p.form,
                        "fitness": p.fitness,
                        "injured": p.injured,
                        "minutes": p.minutes,
                    }
                    for p in team.players
                ],
            }
            for team in result.teams
        ],
        "sample_season": result.as_dict(),
    }
    Path(path).write_text(json.dumps(payload, indent=2), encoding="utf-8")


def _apply_state_file(teams: list[Team], state_path: str) -> list[Team]:
    payload = json.loads(Path(state_path).read_text(encoding="utf-8"))
    state_teams = payload.get("teams", [])
    by_name = {t.get("name"): t for t in state_teams}
    for team in teams:
        st = by_name.get(team.name)
        if not st:
            continue
        team.attack = float(st.get("attack", team.attack))
        team.defense = float(st.get("defense", team.defense))
        team.elo = float(st.get("elo", team.elo))
        players_state = {p.get("name"): p for p in st.get("players", [])}
        if players_state and team.players:
            for p in team.players:
                sp = players_state.get(p.name)
                if not sp:
                    continue
                p.form = float(sp.get("form", p.form))
                p.fitness = float(sp.get("fitness", p.fitness))
                p.injured = bool(sp.get("injured", p.injured))
                p.minutes = int(sp.get("minutes", p.minutes))
        elif st.get("players") and not team.players:
            # rebuild players from state
            from .data.models import Player
            team.players = [
                Player(
                    name=sp.get("name"),
                    position=sp.get("position", "MF"),
                    finishing=float(sp.get("finishing", 1.0)),
                    creativity=float(sp.get("creativity", 1.0)),
                    defense=float(sp.get("defense", 1.0)),
                    pace=float(sp.get("pace", 1.0)),
                    stamina=float(sp.get("stamina", 1.0)),
                    discipline=float(sp.get("discipline", 1.0)),
                    goalkeeping=float(sp.get("goalkeeping", 1.0)),
                    form=float(sp.get("form", 1.0)),
                    fitness=float(sp.get("fitness", 1.0)),
                    injured=bool(sp.get("injured", False)),
                    minutes=int(sp.get("minutes", 0)),
                )
                for sp in st.get("players", [])
            ]
    # Add any teams only present in state? skip to keep CLI predictable.
    return teams


def _match_result_dict(result: MatchResult) -> dict[str, Any]:
    return {
        "home": result.home,
        "away": result.away,
        "home_goals": result.home_goals,
        "away_goals": result.away_goals,
        "events": [
            {
                "minute": event.minute,
                "team": event.team,
                "kind": event.kind,
                "player": event.player,
                "detail": event.detail,
                "xg": event.xg,
            }
            for event in result.events
        ],
        "stats": result.stats,
    }


def _format_table(
    headers: Sequence[str],
    rows: Sequence[Sequence[Any]],
    *,
    right: set[int] | None = None,
) -> str:
    right = right or set()
    widths = [len(str(header)) for header in headers]
    for row in rows:
        for index, cell in enumerate(row):
            widths[index] = max(widths[index], len(str(cell)))

    def render(row: Sequence[Any]) -> str:
        cells = []
        for index, cell in enumerate(row):
            text = str(cell)
            cells.append(text.rjust(widths[index]) if index in right else text.ljust(widths[index]))
        return "  ".join(cells).rstrip()

    header_line = render(headers)
    separator = "  ".join("-" * width for width in widths)
    body = "\n".join(render(row) for row in rows)
    return f"{header_line}\n{separator}\n{body}" if body else f"{header_line}\n{separator}"


def _pct(value: float) -> str:
    return f"{100.0 * value:.1f}%"


def _progress_printer(done: int, total: int) -> None:
    if done == total or done == 1 or done % max(1, total // 10) == 0:
        print(f"  simulated {done:,}/{total:,} seasons", file=sys.stderr)


if __name__ == "__main__":
    raise SystemExit(main())
