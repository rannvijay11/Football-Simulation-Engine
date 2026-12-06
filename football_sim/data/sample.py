from __future__ import annotations

import random
import zlib
from datetime import date, timedelta

from ..fixtures import generate_fixtures
from .models import Match, Player, Team

# Fictional clubs so the demo does not imply real-world accuracy.
SAMPLE_TEAMS: list[Team] = [
    Team("Northbridge United", attack=1.26, defense=0.79, elo=1660),
    Team("Riverside City", attack=1.18, defense=0.85, elo=1620),
    Team("Kingsport FC", attack=1.10, defense=0.91, elo=1575),
    Team("Ashford Rovers", attack=1.02, defense=0.97, elo=1535),
    Team("Westgate Athletic", attack=0.96, defense=1.03, elo=1500),
    Team("Harbour Town", attack=0.90, defense=1.09, elo=1465),
    Team("Meadowvale", attack=0.84, defense=1.15, elo=1430),
    Team("Granite Wanderers", attack=0.74, defense=1.21, elo=1390),
]

FIRST_NAMES = [
    "Leo",
    "Marco",
    "Ethan",
    "Noah",
    "Luca",
    "Kai",
    "Mateo",
    "Owen",
    "Rafael",
    "Diego",
    "Sam",
    "Jonas",
    "Milan",
    "Theo",
    "Andre",
    "Felix",
    "Ibrahim",
    "Yusuf",
    "Tomas",
    "Nico",
    "Daniel",
    "Callum",
    "Ravi",
    "Kenji",
]

LAST_NAMES = [
    "Silva",
    "Costa",
    "Morgan",
    "Reed",
    "Novak",
    "Keller",
    "Santos",
    "Bianchi",
    "Fischer",
    "Hayes",
    "Moreno",
    "Larsen",
    "Okafor",
    "Mensah",
    "Tanaka",
    "Petrov",
    "Walsh",
    "Duarte",
    "Kovac",
    "Nilsen",
    "Adeyemi",
    "Hughes",
    "Rossi",
    "Ivanov",
]


def build_sample_teams() -> list[Team]:
    """Return fresh team objects, each with a generated 11-player squad."""
    teams: list[Team] = []
    for template in SAMPLE_TEAMS:
        rng = random.Random(zlib.crc32(template.name.encode("utf-8")))
        players = _make_squad(template, rng)
        teams.append(
            Team(
                name=template.name,
                attack=template.attack,
                defense=template.defense,
                elo=template.elo,
                players=players,
            )
        )
    return teams


def sample_matches(seasons: int = 10) -> list[Match]:
    """A small historical dataset used by the ``fit`` demo.

    The results are generated from the sample ratings on a proper double
    round-robin schedule, repeated for a few seasons, with a fixed seed.
    That gives the fitter a balanced and large enough sample to recover
    sensible parameters.
    """
    teams = build_sample_teams()
    by_name = {team.name: team for team in teams}
    names = [team.name for team in teams]
    fixtures = generate_fixtures(names, double=True)
    rng = random.Random(20261203)
    matches: list[Match] = []
    start = date(2024, 8, 10)

    for season in range(seasons):
        for fixture in fixtures:
            home = by_name[fixture.home]
            away = by_name[fixture.away]
            home_goals = _poisson(
                max(0.05, 1.35 * home.attack * away.defense * 1.12), rng
            )
            away_goals = _poisson(max(0.05, 1.35 * away.attack * home.defense), rng)
            played = start + timedelta(days=365 * season + 7 * (fixture.matchday - 1))
            matches.append(
                Match(
                    home=home.name,
                    away=away.name,
                    home_goals=home_goals,
                    away_goals=away_goals,
                    date=played.isoformat(),
                )
            )
    return matches


class SampleDataSource:
    def load_teams(self) -> list[Team]:
        return build_sample_teams()

    def load_matches(self) -> list[Match]:
        return sample_matches()


def _make_squad(team: Team, rng: random.Random) -> list[Player]:
    positions = ["GK"] + ["DF"] * 4 + ["MF"] * 3 + ["FW"] * 3
    used: set[str] = set()
    players: list[Player] = []

    for index, position in enumerate(positions):
        name = _unique_name(rng, used)
        if position == "GK":
            finishing, creativity, defense = 0.02, 0.20, 1.40
        elif position == "DF":
            finishing = rng.uniform(0.30, 0.60)
            creativity = rng.uniform(0.55, 0.85)
            defense = rng.uniform(0.95, 1.25) * team.defense
        elif position == "MF":
            finishing = rng.uniform(0.70, 1.10) * (0.85 + 0.15 * team.attack)
            creativity = rng.uniform(1.05, 1.45)
            defense = rng.uniform(0.80, 1.00)
        else:
            finishing = rng.uniform(1.15, 1.65) * (0.85 + 0.15 * team.attack)
            creativity = rng.uniform(0.85, 1.15)
            defense = rng.uniform(0.40, 0.60)

        pace = rng.uniform(0.85, 1.15)
        stamina = rng.uniform(0.85, 1.2)
        discipline = rng.uniform(0.8, 1.2)
        goalkeeping = rng.uniform(1.1, 1.5) if position == "GK" else rng.uniform(0.2, 0.5)
        form = round(rng.uniform(0.9, 1.1), 3)
        fitness = round(rng.uniform(0.9, 1.0), 3)
        players.append(
            Player(
                name=name,
                position=position,
                finishing=round(finishing, 3),
                creativity=round(creativity, 3),
                defense=round(defense, 3),
                pace=round(pace, 3),
                stamina=round(stamina, 3),
                discipline=round(discipline, 3),
                goalkeeping=round(goalkeeping, 3),
                form=form,
                fitness=fitness,
            )
        )
    return players


def _unique_name(rng: random.Random, used: set[str]) -> str:
    for _ in range(100):
        name = f"{rng.choice(FIRST_NAMES)} {rng.choice(LAST_NAMES)}"
        if name not in used:
            used.add(name)
            return name
    # Fallback should never trigger with the pools above, but keep it safe.
    name = f"Player {len(used) + 1}"
    used.add(name)
    return name


def _poisson(lam: float, rng: random.Random) -> int:
    limit = 2.718281828459045 ** (-lam)
    k = 0
    product = 1.0
    while True:
        k += 1
        product *= rng.random()
        if product <= limit:
            return k - 1
