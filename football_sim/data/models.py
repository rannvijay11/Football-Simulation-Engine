from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

POSITIONS = ("GK", "DF", "MF", "FW")


@dataclass
class Player:
    """A squad member.

    Ratings are *relative* multipliers, not absolute ability scores.  A
    finishing value of 1.0 is average for the league; 1.4 is a strong
    finisher.  They primarily drive the play-by-play engine (shot
    selection, chance creation, defending, goalkeeper saves, cards,
    fatigue and injuries) while match odds remain team-model driven.
    """

    name: str
    position: str = "MF"
    finishing: float = 1.0
    creativity: float = 1.0
    defense: float = 1.0
    pace: float = 1.0
    stamina: float = 1.0
    discipline: float = 1.0
    goalkeeping: float = 1.0
    form: float = 1.0
    fitness: float = 1.0
    injured: bool = False
    minutes: int = 0
    age: int | None = None
    market_value: int | None = None
    personality: str = ""

    def __post_init__(self) -> None:
        if self.position not in POSITIONS:
            raise ValueError(f"position must be one of {POSITIONS}, got {self.position!r}")
        numeric = {
            "finishing": self.finishing,
            "creativity": self.creativity,
            "defense": self.defense,
            "pace": self.pace,
            "stamina": self.stamina,
            "discipline": self.discipline,
            "goalkeeping": self.goalkeeping,
            "form": self.form,
            "fitness": self.fitness,
        }
        for label, value in numeric.items():
            if value <= 0:
                raise ValueError(f"{label} must be positive")
        if not 0.5 <= self.fitness <= 1.2:
            # Allow slightly above/below normal but keep values sane.
            raise ValueError("fitness must be between 0.5 and 1.2")
        if not 0.5 <= self.form <= 1.5:
            raise ValueError("form must be between 0.5 and 1.5")
        if self.minutes < 0:
            raise ValueError("minutes cannot be negative")
        if self.age is not None and not 15 <= self.age <= 55:
            raise ValueError("age must be between 15 and 55")
        if self.market_value is not None and self.market_value < 0:
            raise ValueError("market value cannot be negative")

    @property
    def available(self) -> bool:
        return not self.injured and self.fitness >= 0.6

    @property
    def overall(self) -> float:
        if self.position == "GK":
            base = 0.55 * self.goalkeeping + 0.20 * self.defense + 0.15 * self.creativity + 0.10 * self.pace
        elif self.position == "DF":
            base = 0.45 * self.defense + 0.15 * self.pace + 0.15 * self.creativity + 0.15 * self.finishing + 0.10 * self.stamina
        elif self.position == "MF":
            base = 0.30 * self.creativity + 0.20 * self.defense + 0.20 * self.finishing + 0.15 * self.pace + 0.15 * self.stamina
        else:
            base = 0.40 * self.finishing + 0.20 * self.pace + 0.20 * self.creativity + 0.10 * self.stamina + 0.10 * self.defense
        return base * (0.75 + 0.25 * self.form) * (0.75 + 0.25 * min(self.fitness, 1.0))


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
    # Extra names a club is known by in other data sources (for example
    # "Manchester City" for "Man City").  They are only used to resolve
    # references; the canonical ``name`` is what gets displayed everywhere.
    aliases: list[str] = field(default_factory=list)
    personality: str = ""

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
    play_id: str | None = None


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
