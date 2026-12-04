from __future__ import annotations

from dataclasses import dataclass
from typing import Sequence


@dataclass(frozen=True)
class Fixture:
    home: str
    away: str
    matchday: int = 0


def generate_fixtures(teams: Sequence[str], double: bool = True) -> list[Fixture]:
    """Generate a round-robin schedule using the circle method.

    If the number of teams is odd, a bye is inserted.  With ``double=True``
    the reverse fixtures are appended, producing a standard double
    round-robin season.
    """
    names = list(teams)
    if len(names) < 2:
        raise ValueError("at least two teams are needed")
    if len(set(names)) != len(names):
        raise ValueError("team names must be unique")

    bye = "__BYE__"
    if len(names) % 2:
        names.append(bye)

    n = len(names)
    rounds = n - 1
    rotation = names[:]
    fixtures: list[Fixture] = []

    for round_index in range(rounds):
        for index in range(n // 2):
            first = rotation[index]
            second = rotation[n - 1 - index]
            if first == bye or second == bye:
                continue
            if round_index % 2 == 0:
                home, away = first, second
            else:
                home, away = second, first
            fixtures.append(Fixture(home=home, away=away, matchday=round_index + 1))

        # Fix the first team and rotate the rest.
        rotation = [rotation[0], rotation[-1]] + rotation[1:-1]

    if double:
        reverse = [
            Fixture(home=fixture.away, away=fixture.home, matchday=fixture.matchday + rounds)
            for fixture in fixtures
        ]
        fixtures.extend(reverse)

    return fixtures
