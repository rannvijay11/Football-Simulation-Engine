from __future__ import annotations

import argparse
import json
from pathlib import Path

from .career import ManagerCareer

DEFAULT_SAVE = str(Path(__file__).resolve().parent / "saves" / "career.json")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="python -m Game", description="FM27-style deep career mode")
    sub = parser.add_subparsers(dest="command", required=True)

    clubs = sub.add_parser("clubs", help="List playable clubs")
    clubs.add_argument("--country", help="Filter by country")
    clubs.add_argument("--search", help="Search club name")
    clubs.set_defaults(func=cmd_clubs)

    new = sub.add_parser("new", help="Create a new manager career")
    new.add_argument("--manager", required=True)
    new.add_argument("--club", required=True)
    new.add_argument("--countries", help="Comma-separated countries to include; default all")
    new.add_argument("--seed", type=int, default=2027)
    new.add_argument("--save", default=DEFAULT_SAVE)
    new.set_defaults(func=cmd_new)

    show = sub.add_parser("show", help="Show manager dashboard")
    show.add_argument("--save", default=DEFAULT_SAVE)
    show.set_defaults(func=cmd_show)

    adv = sub.add_parser("advance", help="Advance one or more seasons")
    adv.add_argument("--save", default=DEFAULT_SAVE)
    adv.add_argument("--seasons", type=int, default=1)
    adv.add_argument("--no-transfers", action="store_true")
    adv.add_argument("--transfer-activity", type=float, default=0.10)
    adv.set_defaults(func=cmd_advance)

    job = sub.add_parser("job", help="Accept a job offer / switch club")
    job.add_argument("--save", default=DEFAULT_SAVE)
    job.add_argument("--club", required=True)
    job.set_defaults(func=cmd_job)

    web = sub.add_parser("web", help="Run FM27 web UI")
    web.add_argument("--host", default="127.0.0.1")
    web.add_argument("--port", type=int, default=8127)
    web.add_argument("--open", action="store_true")
    web.set_defaults(func=cmd_web)
    return parser


def _load(save: str, *, seed: int | None = None) -> ManagerCareer:
    return ManagerCareer.load(save, seed=seed)


def cmd_clubs(args: argparse.Namespace) -> int:
    from football_sim.sim.career import Career

    career = Career.from_packs(countries=[args.country] if args.country else None)
    needle = (args.search or "").lower().strip()
    for league in career._sorted_leagues():
        for name in league.teams:
            if needle and needle not in name.lower():
                continue
            print(f"{league.country}\t{league.name}\t{name}")
    return 0


def cmd_new(args: argparse.Namespace) -> int:
    countries = [c.strip() for c in (args.countries or "").split(",") if c.strip()] or None
    career = ManagerCareer.create(
        manager_name=args.manager,
        club_name=args.club,
        countries=countries,
        seed=args.seed,
    )
    career.save(args.save)
    print(json.dumps(career.dashboard(), indent=2, ensure_ascii=False))
    return 0


def cmd_show(args: argparse.Namespace) -> int:
    career = _load(args.save)
    print(json.dumps(career.dashboard(), indent=2, ensure_ascii=False))
    return 0


def cmd_advance(args: argparse.Namespace) -> int:
    career = _load(args.save)
    reports = career.advance(
        seasons=args.seasons,
        transfers=not args.no_transfers,
        transfer_activity=args.transfer_activity,
    )
    career.save(args.save)
    print(json.dumps({"season": career.season, "reports": reports, "manager": career.manager.as_dict()}, indent=2, ensure_ascii=False))
    return 0


def cmd_job(args: argparse.Namespace) -> int:
    career = _load(args.save)
    result = career.accept_job(args.club)
    career.save(args.save)
    print(json.dumps(result, indent=2, ensure_ascii=False))
    return 0


def cmd_web(args: argparse.Namespace) -> int:
    from .web import serve
    serve(host=args.host, port=args.port, open_browser=args.open)
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    return args.func(args)
