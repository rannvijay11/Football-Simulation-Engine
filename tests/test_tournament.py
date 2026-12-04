import random
import unittest

from football_sim.data.models import Team
from football_sim.ratings.models import PoissonModel
from football_sim.sim.tournament import KnockoutSimulator, _seed_order


class TournamentTests(unittest.TestCase):
    def setUp(self):
        self.teams = [f"Team {index}" for index in range(8)]
        self.model = PoissonModel(
            {
                team: Team(team, attack=1.0 + 0.05 * index, defense=1.15 - 0.04 * index)
                for index, team in enumerate(self.teams)
            }
        )

    def test_seed_order(self):
        self.assertEqual(_seed_order(2), [1, 2])
        self.assertEqual(_seed_order(4), [1, 4, 2, 3])
        self.assertEqual(_seed_order(8), [1, 8, 4, 5, 2, 7, 3, 6])

    def test_eight_team_bracket(self):
        simulator = KnockoutSimulator(self.model, rng=random.Random(21))
        result = simulator.simulate(self.teams, randomize=False)
        self.assertEqual([round_.name for round_ in result.rounds], [
            "Quarter-final",
            "Semi-final",
            "Final",
        ])
        self.assertEqual(sum(len(round_.ties) for round_ in result.rounds), 7)
        self.assertIn(result.champion, self.teams)
        for round_ in result.rounds:
            for tie in round_.ties:
                self.assertIn(tie.winner, {tie.home, tie.away})

    def test_six_team_bracket_with_byes(self):
        teams = self.teams[:6]
        simulator = KnockoutSimulator(self.model, rng=random.Random(22))
        result = simulator.simulate(teams, randomize=False)
        self.assertEqual(sum(len(round_.ties) for round_ in result.rounds), 5)
        self.assertIn(result.champion, teams)

    def test_champion_probabilities_sum_to_one(self):
        simulator = KnockoutSimulator(self.model, rng=random.Random(23))
        probabilities = simulator.champion_probabilities(self.teams, 200)
        self.assertAlmostEqual(
            sum(row["champion_probability"] for row in probabilities), 1.0, places=9
        )
        self.assertEqual(len(probabilities), len(self.teams))

    def test_ties_always_have_a_winner(self):
        simulator = KnockoutSimulator(self.model, rng=random.Random(24))
        for _ in range(100):
            result = simulator.simulate(self.teams)
            self.assertTrue(result.champion)
            for round_ in result.rounds:
                for tie in round_.ties:
                    self.assertTrue(tie.winner)
                    self.assertIn(tie.winner, {tie.home, tie.away})


if __name__ == "__main__":
    unittest.main()
