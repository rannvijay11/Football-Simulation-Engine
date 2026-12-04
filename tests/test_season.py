import random
import unittest
from collections import Counter

from football_sim.data.models import Team
from football_sim.fixtures import generate_fixtures
from football_sim.ratings.models import PoissonModel
from football_sim.sim.season import LeagueTable, SeasonSimulator


class FixtureTests(unittest.TestCase):
    def test_eight_team_double_round_robin(self):
        teams = [f"T{i}" for i in range(8)]
        fixtures = generate_fixtures(teams, double=True)
        self.assertEqual(len(fixtures), 56)

        total = Counter()
        home = Counter()
        away = Counter()
        pairs = Counter()
        for fixture in fixtures:
            total[fixture.home] += 1
            total[fixture.away] += 1
            home[fixture.home] += 1
            away[fixture.away] += 1
            pairs[tuple(sorted((fixture.home, fixture.away)))] += 1

        self.assertTrue(all(total[team] == 14 for team in teams))
        self.assertTrue(all(home[team] == 7 for team in teams))
        self.assertTrue(all(away[team] == 7 for team in teams))
        self.assertTrue(all(count == 2 for count in pairs.values()))

    def test_odd_team_count(self):
        teams = [f"T{i}" for i in range(7)]
        fixtures = generate_fixtures(teams, double=True)
        self.assertEqual(len(fixtures), 42)
        total = Counter()
        for fixture in fixtures:
            total[fixture.home] += 1
            total[fixture.away] += 1
        self.assertTrue(all(total[team] == 12 for team in teams))


class LeagueTableTests(unittest.TestCase):
    def test_points_and_goal_difference(self):
        table = LeagueTable(["A", "B", "C"])
        table.record("A", "B", 2, 1)
        table.record("B", "C", 0, 0)
        table.record("C", "A", 3, 1)
        rows = table.sorted_rows()
        by_team = {row.team: row for row in rows}

        self.assertEqual(by_team["A"].points, 3)
        self.assertEqual(by_team["B"].points, 1)
        self.assertEqual(by_team["C"].points, 4)
        self.assertEqual(by_team["A"].goal_difference, -1)
        self.assertEqual(by_team["C"].goal_difference, 2)
        self.assertEqual(rows[0].team, "C")


class SeasonSimulatorTests(unittest.TestCase):
    def setUp(self):
        self.model = PoissonModel(
            {
                "Strong": Team("Strong", attack=1.4, defense=0.7),
                "Good": Team("Good", attack=1.15, defense=0.9),
                "Mid": Team("Mid", attack=1.0, defense=1.0),
                "Weak": Team("Weak", attack=0.8, defense=1.2),
            }
        )
        self.teams = ["Strong", "Good", "Mid", "Weak"]

    def test_single_season(self):
        simulator = SeasonSimulator(self.model, self.teams, rng=random.Random(5))
        result = simulator.simulate()
        self.assertEqual(len(result.table), 4)
        self.assertTrue(all(row.played == 6 for row in result.table))
        self.assertIn(result.champion, self.teams)

    def test_monte_carlo_probabilities(self):
        simulator = SeasonSimulator(self.model, self.teams, rng=random.Random(6))
        projections = simulator.monte_carlo(
            200, top_n=2, relegation_n=1
        )
        self.assertEqual(len(projections), 4)
        self.assertAlmostEqual(sum(p.title_probability for p in projections), 1.0, places=9)
        self.assertAlmostEqual(sum(p.top_n_probability for p in projections), 2.0, places=9)
        self.assertAlmostEqual(
            sum(p.relegation_probability for p in projections), 1.0, places=9
        )
        self.assertGreater(projections[0].title_probability, projections[-1].title_probability)


if __name__ == "__main__":
    unittest.main()
