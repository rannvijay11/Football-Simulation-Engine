import random
import unittest

from football_sim.data.models import Team
from football_sim.data.sample import build_sample_teams
from football_sim.ratings.models import PoissonModel
from football_sim.sim.playbyplay import PlayByPlaySimulator


class PlayByPlayTests(unittest.TestCase):
    def setUp(self):
        teams = build_sample_teams()
        self.teams = {team.name: team for team in teams}
        self.model = PoissonModel(self.teams)
        self.names = list(self.teams)

    def test_goal_events_match_score(self):
        simulator = PlayByPlaySimulator(self.model, self.teams, rng=random.Random(11))
        result = simulator.simulate(self.names[0], self.names[1])
        goals = [event for event in result.events if event.kind == "goal"]
        self.assertEqual(len(goals), result.home_goals + result.away_goals)
        self.assertEqual(
            sum(1 for event in goals if event.team == self.names[0]), result.home_goals
        )
        self.assertEqual(
            sum(1 for event in goals if event.team == self.names[1]), result.away_goals
        )

    def test_stats_are_consistent(self):
        simulator = PlayByPlaySimulator(self.model, self.teams, rng=random.Random(12))
        result = simulator.simulate(self.names[0], self.names[1])
        stats = result.stats
        home, away = self.names[0], self.names[1]

        self.assertAlmostEqual(stats["possession"][home] + stats["possession"][away], 100.0, places=1)
        for team in (home, away):
            self.assertGreaterEqual(stats["shots"][team], result.home_goals if team == home else result.away_goals)
            self.assertGreaterEqual(stats["shots_on_target"][team], result.home_goals if team == home else result.away_goals)
            self.assertLessEqual(stats["shots_on_target"][team], stats["shots"][team])
            self.assertGreaterEqual(stats["xg"][team], 0)
            self.assertGreaterEqual(stats["corners"][team], 0)
            self.assertGreaterEqual(stats["fouls"][team], 0)

    def test_every_goal_is_a_shot_on_target(self):
        simulator = PlayByPlaySimulator(self.model, self.teams, rng=random.Random(15))
        home, away = self.names[0], self.names[1]
        for _ in range(20):
            result = simulator.simulate(home, away)
            self.assertGreaterEqual(result.stats["shots_on_target"][home], result.home_goals)
            self.assertGreaterEqual(result.stats["shots_on_target"][away], result.away_goals)

    def test_events_are_sorted(self):
        simulator = PlayByPlaySimulator(self.model, self.teams, rng=random.Random(13))
        result = simulator.simulate(self.names[0], self.names[1])
        minutes = [event.minute for event in result.events]
        self.assertEqual(minutes, sorted(minutes))

    def test_teams_without_players_still_work(self):
        model = PoissonModel({"A": Team("A"), "B": Team("B")})
        simulator = PlayByPlaySimulator(model, {"A": Team("A"), "B": Team("B")}, rng=random.Random(14))
        result = simulator.simulate("A", "B")
        self.assertGreaterEqual(result.home_goals, 0)
        self.assertGreaterEqual(result.away_goals, 0)
        self.assertTrue(any(event.kind == "kickoff" for event in result.events))

    def test_tactical_sub_handles_goalkeeper_only_lineup(self):
        from football_sim.data.models import Player

        keeper_team = Team(
            "Keepers",
            players=[Player("K1", position="GK"), Player("K2", position="GK")],
        )
        other = self.teams[self.names[0]]
        model = PoissonModel({"Keepers": keeper_team, self.names[0]: other})
        simulator = PlayByPlaySimulator(
            model,
            {"Keepers": keeper_team, self.names[0]: other},
            rng=random.Random(31),
        )
        state = simulator._prepare_team_state(keeper_team)
        events = []
        subs_used = {"Keepers": 0}
        windows = {"Keepers": 0}
        # This used to raise IndexError when the list of outfield players was
        # empty and `sorted(...)[0]` was reached.
        for minute in range(55, 91):
            simulator._maybe_tactical_sub(
                "Keepers", state, minute, 0, 1, events, subs_used, windows
            )
        self.assertEqual(state["subs_made"], 0)

    def test_tactical_sub_handles_empty_lineup(self):
        model = PoissonModel({"A": Team("A"), "B": Team("B")})
        simulator = PlayByPlaySimulator(model, {"A": Team("A"), "B": Team("B")}, rng=random.Random(32))
        state = simulator._prepare_team_state(Team("A"))
        # Must be a no-op rather than an IndexError for a club with no squad.
        simulator._maybe_tactical_sub("A", state, 70, 0, 1, [], {"A": 0}, {"A": 0})
        self.assertEqual(state["subs_made"], 0)

    def test_player_phase3_stats_present(self):
        simulator = PlayByPlaySimulator(self.model, self.teams, rng=random.Random(21))
        result = simulator.simulate(self.names[0], self.names[1])
        stats = result.stats
        for key in ("substitutions", "injuries", "lineups", "players"):
            self.assertIn(key, stats)
        self.assertIn(self.names[0], stats["lineups"])
        self.assertIn(self.names[0], stats["players"])
        # man of the match can be None only in degenerate cases
        self.assertIsNotNone(stats.get("man_of_the_match"))


if __name__ == "__main__":
    unittest.main()
