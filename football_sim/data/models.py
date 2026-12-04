from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

POSITIONS = ("GK", "DF", "MF", "FW")


@dataclass(frozen=True)
class Player:
    """A squad member.

    Ratings are *relative* multipliers, not absolute ability scores.  A
    finishing value of 1.0 is average for the league; 1.4 is a strong
    finisher.  They only matter in the play-by-play engine, where they
    decide who takes shots and who scores.
    """

    name: str
    position: str = "MF"
    finishing: float = 1.0
    creativity: float = 1.0
    defense: float = 1.0

    def __post_init__(self) -> None:
        if self.position not in POSITIONS:
            raise ValueError(f"position must be one of {POSITIONS}, got {self.position!r}")
        if self.finishing <= 0 or self.creativity <= 0 or self.defense <= 0:
            raise ValueError("player ratings must be positive")


@dataclass
class Team:
    """A team's strength profile.

    ``attack`` is an attacking multiplier (1.0 = league average).
    ``defense`` is a *defensive weakness* multiplier: lower is better,
    because expected goals against are multiplied by it.  A value of 0.8
    means the team concedes about 20% fewer goals than average.
    """

    name: str
    attack: float = 1.0
    defense: float = 1.0
    elo: float = 1500.0
    players: list[Player] = field(default_factory=list)

    def __post_init__(self) -> None:
        if not self.name.strip():
            raise ValueError("team name cannot be empty")
        if self.attack <= 0 or self.defense <= 0:
            raise ValueError("attack and defense multipliers must be positive")

    @property
    def defensive_strength(self) -> float:
        """Higher-is-better view of the defense rating."""
        return 1.0 / self.defense


@dataclass(frozen=True)
class Match:
    """A historical result, used to fit the model."""

    home: str
    away: str
    home_goals: int
    away_goals: int
    date: str | None = None
    neutral: bool = False

    def __post_init__(self) -> None:
        if self.home_goals < 0 or self.away_goals < 0:
            raise ValueError("goals cannot be negative")


@dataclass(frozen=True)
class Event:
    """One thing that happened during a simulated match."""

    minute: int
    team: str
    kind: str
    player: str | None = None
    detail: str | None = None
    xg: float | None = None


@dataclass
class MatchResult:
    home: str
    away: str
    home_goals: int
    away_goals: int
    events: list[Event] = field(default_factory=list)
    stats: dict[str, Any] = field(default_factory=dict)

    @property
    def total_goals(self) -> int:
        return self.home_goals + self.away_goals

    @property
    def outcome(self) -> str:
        if self.home_goals > self.away_goals:
            return "H"
        if self.home_goals < self.away_goals:
            return "A"
        return "D"

    @property
    def scoreline(self) -> str:
        return f"{self.home_goals}-{self.away_goals}"


@dataclass
class TableRow:
    team: str
    played: int = 0
    won: int = 0
    drawn: int = 0
    lost: int = 0
    goals_for: int = 0
    goals_against: int = 0
    points: int = 0
    form: list[str] = field(default_factory=list)

    @property
    def goal_difference(self) -> int:
        return self.goals_for - self.goals_against

    def record(self, goals_for: int, goals_against: int) -> None:
        self.played += 1
        self.goals_for += goals_for
        self.goals_against += goals_against
        if goals_for > goals_against:
            self.won += 1
            self.points += 3
            self.form.append("W")
        elif goals_for < goals_against:
            self.lost += 1
            self.form.append("L")
        else:
            self.drawn += 1
            self.points += 1
            self.form.append("D")
        # Keep only the most recent five results.
        self.form = self.form[-5:]

    def as_dict(self) -> dict[str, Any]:
        return {
            "team": self.team,
            "played": self.played,
            "won": self.won,
            "drawn": self.drawn,
            "lost": self.lost,
            "goals_for": self.goals_for,
            "goals_against": self.goals_against,
            "goal_difference": self.goal_difference,
            "points": self.points,
            "form": "".join(self.form),
        }
