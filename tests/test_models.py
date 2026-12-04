import math
import unittest

from football_sim.data.models import Match, Team
from football_sim.data.sample import build_sample_teams, sample_matches
from football_sim.ratings.models import DixonColesModel, PoissonModel


class ModelTests(unittest.TestCase):
    def test_poisson_model_expected_goals(self):
        home = Team("Home", attack=1.2, defense=0.8)
        away = Team("Away", attack=0.9, defense=1.1)
        model = PoissonModel({"Home": home, "Away": away})
        lam_home, lam_away = model.expected_goals("Home", "Away")
        self.assertGreater(lam_home, lam_away)
        self.assertGreater(lam_home, 0)
        self.assertGreater(lam_away, 0)

    def test_poisson_model_unknown_team(self):
        model = PoissonModel({"Home": Team("Home")})
        with self.assertRaises(KeyError):
            model.expected_goals("Home", "Missing")

    def test_fit_returns_positive_expected_goals(self):
        matches = sample_matches(seasons=1)
        model = DixonColesModel.fit(matches, iterations=300)
        for home in model.teams:
            for away in model.teams:
                if home == away:
                    continue
                lam_home, lam_away = model.expected_goals(home, away)
                self.assertGreater(lam_home, 0)
                self.assertGreater(lam_away, 0)
                self.assertTrue(math.isfinite(lam_home))
                self.assertTrue(math.isfinite(lam_away))

    def test_fit_detects_home_advantage(self):
        # A balanced two-team mini-league with a deliberately large home
        # effect.  The fitter should recover a positive home advantage.
        matches = []
        for _ in range(200):
            matches.append(Match("A", "B", 2, 1))
            matches.append(Match("B", "A", 2, 1))
        model = DixonColesModel.fit(matches, iterations=400)
        self.assertGreater(model.home_adv, 0.05)

    def test_fit_round_trip(self):
        matches = sample_matches(seasons=1)
        model = DixonColesModel.fit(matches, iterations=200)
        restored = DixonColesModel.from_dict(model.to_dict())
        for home in model.teams:
            for away in model.teams:
                if home == away:
                    continue
                self.assertAlmostEqual(
                    model.expected_goals(home, away)[0],
                    restored.expected_goals(home, away)[0],
                    places=9,
                )

    def test_sample_teams_have_squads(self):
        teams = build_sample_teams()
        self.assertGreaterEqual(len(teams), 2)
        for team in teams:
            self.assertEqual(len(team.players), 11)
            self.assertEqual(sum(1 for p in team.players if p.position == "GK"), 1)


if __name__ == "__main__":
    unittest.main()
