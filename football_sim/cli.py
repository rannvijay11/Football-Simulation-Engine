from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any, Iterable, Sequence

from .data.csv_source import load_matches_csv, load_teams_csv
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

    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--teams-csv", help="CSV with team ratings (name,attack,defense,elo)")
    common.add_argument("--players-csv", help="CSV with player squads")
    common.add_argument("--matches-csv", help="CSV with historical results; enables Dixon-Coles fitting")
    common.add_argument("--model", help="JSON model produced by the fit command")
    common.add_argument("--seed", type=int, default=None, help="random seed for reproducible runs")

    subparsers = parser.add_subparsers(dest="command", required=True)

    teams_parser = subparsers.add_parser(
        "teams", parents=[common], help="list teams and ratings"
    )
    teams_parser.add_argument("--json", action="store_true")
    teams_parser.set_defaults(func=cmd_teams)

    match_parser = subparsers.add_parser(
        "match", parents=[common], help="forecast and simulate one match"
    )
    match_parser.add_argument("home")
    match_parser.add_argument("away")
    match_parser.add_argument("--sims", type=int, default=10000, help="Monte Carlo runs (0 disables)")
    match_parser.add_argument("--json", action="store_true")
    match_parser.set_defaults(func=cmd_match)

    play_parser = subparsers.add_parser(
        "play", parents=[common], help="minute-by-minute match simulation"
    )
    play_parser.add_argument("home")
    play_parser.add_argument("away")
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
    season_parser.add_argument("--json", action="store_true")
    season_parser.set_defaults(func=cmd_season)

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

    return parser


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

    forecast = simulator.forecast(args.home, args.away)
    summary = simulator.simulate_many(args.home, args.away, args.sims) if args.sims > 0 else None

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
    team_map = {team.name: team for team in teams}

    # If the model was fitted on a different club list, create lightweight
    # placeholders so the play-by-play engine can still run.
    names = model.teams if isinstance(model, DixonColesModel) else list(team_map)
    for name in names:
        team_map.setdefault(name, Team(name=name))

    result = PlayByPlaySimulator(model, team_map, rng=make_rng(args.seed)).simulate(
        args.home, args.away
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

    rng = make_rng(args.seed)
    simulator = SeasonSimulator(model, names, rng=rng, double=not args.single)
    sample_result = simulator.simulate(include_results=False)

    projections: list[TeamProjection] = []
    if args.sims > 0:
        progress = _progress_printer if args.progress else None
        # Small leagues would otherwise fail the default top-N/relegation
        # configuration; clamp the groups to the number of teams.
        top_n = min(args.top_n, len(names))
        relegation_n = min(args.relegation_n, max(0, len(names) - top_n))
        projections = simulator.monte_carlo(
            args.sims,
            top_n=top_n,
            relegation_n=relegation_n,
            progress=progress,
        )

    if args.json:
        payload = {
            "sample_season": sample_result.as_dict(),
            "projections": [projection.as_dict() for projection in projections],
            "simulations": args.sims,
        }
        print(json.dumps(payload, indent=2))
        return 0

    if not args.no_table:
        print(f"Sample season ({len(names)} teams, {'double' if not args.single else 'single'} round-robin)")
        print()
        _print_season_table(sample_result)
        print()

    if projections:
        print(f"Projections over {args.sims:,} simulated seasons")
        print()
        _print_projections(projections)
    else:
        print("Set --sims to a positive number for title/relegation probabilities.")
    return 0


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


def cmd_fit(args: argparse.Namespace) -> int:
    matches_path = args.matches_csv or str(DEFAULT_MATCHES)
    matches = load_matches_csv(matches_path)
    if not matches:
        raise ValueError(f"no matches found in {matches_path}")

    model = DixonColesModel.fit(
        matches,
        regularization=args.regularization,
        iterations=args.iterations,
        half_life_days=args.half_life_days,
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


def _load_teams(args: argparse.Namespace) -> list[Team]:
    if args.teams_csv:
        return load_teams_csv(args.teams_csv, args.players_csv)
    teams = build_sample_teams()
    if args.players_csv:
        from .data.csv_source import load_players_csv

        squads = load_players_csv(args.players_csv)
        by_name = {team.name: team for team in teams}
        for name, players in squads.items():
            if name in by_name:
                by_name[name].players = players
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
        matches = load_matches_csv(args.matches_csv)
    if not matches:
        return PoissonModel({team.name: team for team in teams}), []

    model = DixonColesModel.fit(
        matches,
        regularization=getattr(args, "regularization", 0.01),
        iterations=getattr(args, "iterations", 1000),
        half_life_days=getattr(args, "half_life_days", None),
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
    ]
    print(_format_table(["Stat", home, away], rows, right={1, 2}))
    print()

    if all_events:
        events = result.events
    else:
        interesting = {"goal", "red_card", "yellow_card", "half_time", "full_time"}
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
