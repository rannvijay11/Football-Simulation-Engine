import random
import unittest

from football_sim.data.models import Team
from football_sim.ratings.models import PoissonModel
from football_sim.sim.match import MatchSimulator


class MatchSimulatorTests(unittest.TestCase):
    def setUp(self):
        self.model = PoissonModel(
            {
                "Home": Team("Home", attack=1.25, defense=0.85),
                "Away": Team("Away", attack=0.95, defense=1.05),
            }
        )
        self.simulator = MatchSimulator(self.model, rng=random.Random(99))

    def test_forecast_probabilities(self):
        forecast = self.simulator.forecast("Home", "Away")
        self.assertAlmostEqual(forecast.home_win + forecast.draw + forecast.away_win, 1.0, places=9)
        self.assertGreater(forecast.home_win, forecast.away_win)
        self.assertTrue(0.0 <= forecast.over_2_5 <= 1.0)
        self.assertTrue(0.0 <= forecast.both_teams_score <= 1.0)

    def test_monte_carlo_close_to_exact(self):
        forecast = self.simulator.forecast("Home", "Away")
        summary = self.simulator.simulate_many("Home", "Away", 20000)
        self.assertAlmostEqual(summary.home_win_probability, forecast.home_win, delta=0.03)
        self.assertAlmostEqual(summary.draw_probability, forecast.draw, delta=0.03)
        self.assertAlmostEqual(summary.away_win_probability, forecast.away_win, delta=0.03)

    def test_simulate_returns_consistent_result(self):
        result = self.simulator.simulate("Home", "Away")
        self.assertGreaterEqual(result.home_goals, 0)
        self.assertGreaterEqual(result.away_goals, 0)
        self.assertIn(result.outcome, {"H", "D", "A"})
        self.assertEqual(result.scoreline, f"{result.home_goals}-{result.away_goals}")

    def test_expected_goals_reasonable(self):
        lam_home, lam_away = self.simulator.expected_goals("Home", "Away")
        self.assertGreater(lam_home, 1.0)
        self.assertLess(lam_home, 2.5)
        self.assertGreater(lam_away, 0.5)
        self.assertLess(lam_away, 1.5)


if __name__ == "__main__":
    unittest.main()
