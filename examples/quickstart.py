"""Minimal library example.

Run from the project root:

    python3 examples/quickstart.py
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from football_sim.data.sample import build_sample_teams
from football_sim.ratings.models import PoissonModel
from football_sim.sim.match import MatchSimulator
from football_sim.sim.season import SeasonSimulator
from football_sim.utils.rng import make_rng


def main() -> None:
    teams = build_sample_teams()
    by_name = {team.name: team for team in teams}
    model = PoissonModel(by_name)
    rng = make_rng(42)

    home = "Northbridge United"
    away = "Riverside City"

    # Exact match distribution.
    match_sim = MatchSimulator(model, rng=rng)
    forecast = match_sim.forecast(home, away)
    print(f"{home} vs {away}")
    print(
        f"  home win {forecast.home_win:.1%} | draw {forecast.draw:.1%} | "
        f"away win {forecast.away_win:.1%}"
    )
    print(
        f"  expected goals {forecast.expected_home_goals:.2f} - "
        f"{forecast.expected_away_goals:.2f}"
    )
    print(f"  most likely score: {forecast.top_scorelines[0][0]}")
    print()

    # Season projections.
    season_sim = SeasonSimulator(model, list(by_name), rng=rng)
    projections = season_sim.monte_carlo(1000, top_n=4, relegation_n=3)
    print("Title probabilities (1,000 seasons)")
    for projection in projections:
        print(
            f"  {projection.team:<22} "
            f"title {projection.title_probability:>5.1%}  "
            f"top-4 {projection.top_n_probability:>5.1%}  "
            f"relegation {projection.relegation_probability:>5.1%}"
        )


if __name__ == "__main__":
    main()
