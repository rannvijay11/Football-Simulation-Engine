import tempfile
import unittest
from pathlib import Path

from football_sim.data.csv_source import load_league, load_matches_csv, load_teams_csv


class CsvTests(unittest.TestCase):
    def test_load_teams_players_and_matches(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "teams.csv").write_text(
                "name,attack,defense,elo\nAlpha,1.2,0.8,1600\nBeta,0.9,1.1,1450\n",
                encoding="utf-8",
            )
            (root / "players.csv").write_text(
                "team,name,position,finishing,creativity,defense\n"
                "Alpha,Alex Striker,FW,1.4,1.0,0.5\n"
                "Alpha,Sam Keeper,GK,0.1,0.2,1.4\n",
                encoding="utf-8",
            )
            (root / "matches.csv").write_text(
                "date,home_team,away_team,home_score,away_score\n"
                "2026-01-01,Alpha,Beta,2,1\n"
                "2026-01-08,Beta,Alpha,0,0\n",
                encoding="utf-8",
            )

            teams, matches = load_league(root)
            self.assertEqual([team.name for team in teams], ["Alpha", "Beta"])
            self.assertEqual(len(teams[0].players), 2)
            self.assertEqual(teams[0].players[0].position, "FW")
            self.assertEqual(len(matches), 2)
            self.assertEqual(matches[0].home, "Alpha")
            self.assertEqual(matches[0].home_goals, 2)
            self.assertEqual(matches[1].date, "2026-01-08")

    def test_headers_are_flexible(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "matches.csv"
            path.write_text(
                "home,away,hg,ag\nA,B,1,0\n",
                encoding="utf-8",
            )
            matches = load_matches_csv(path)
            self.assertEqual(matches[0].home, "A")
            self.assertEqual(matches[0].away_goals, 0)

    def test_missing_team_name_is_an_error(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "teams.csv"
            path.write_text("attack,defense\n1.0,1.0\n", encoding="utf-8")
            with self.assertRaises(ValueError):
                load_teams_csv(path)

    def test_aliases_attach_players_and_normalise_matches(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "teams.csv").write_text(
                "name,attack,defense,elo,aliases\n"
                "Man City,1.4,0.8,1600,Manchester City;City\n"
                "Man United,1.0,1.0,1500,\n",
                encoding="utf-8",
            )
            (root / "players.csv").write_text(
                "team,name,position\n"
                "Manchester City,Erling Haaland,FW\n",
                encoding="utf-8",
            )
            (root / "matches.csv").write_text(
                "date,home,away,hg,ag\n"
                "2026-01-01,Manchester City,Man United,3,0\n",
                encoding="utf-8",
            )

            teams, matches = load_league(root)

            self.assertEqual([team.name for team in teams], ["Man City", "Man United"])
            self.assertEqual(teams[0].aliases, ["Manchester City", "City"])
            self.assertEqual([player.name for player in teams[0].players], ["Erling Haaland"])
            self.assertEqual(matches[0].home, "Man City")
            self.assertEqual(matches[0].away, "Man United")


if __name__ == "__main__":
    unittest.main()
