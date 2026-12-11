from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from Game.career import ManagerCareer
from Game.data import load_world
from Game.logos import ASSETS_DIR, CLUB_LOGOS, LEAGUE_LOGOS, club_logo, league_logo

REPO_ROOT = Path(__file__).resolve().parent.parent
DATA_DIR = REPO_ROOT / "data"


class GameCareerTests(unittest.TestCase):
    def setUp(self) -> None:
        self.career = ManagerCareer.create(
            manager_name="Test Manager",
            club_name="Arsenal",
            countries=["England"],
            seed=11,
        )

    def test_dashboard_uses_real_club_and_logos(self) -> None:
        data = self.career.dashboard()
        self.assertEqual(data["club"]["name"], "Arsenal")
        self.assertEqual(data["league"]["id"], "epl_2026_27")
        self.assertTrue(data["club"]["logo"].startswith("/assets/logos/clubs/"))
        self.assertTrue(data["league"]["logo"].startswith("/assets/logos/leagues/"))
        self.assertGreater(data["club"]["squad_size"], 0)
        self.assertEqual(len(data["current_table"]), 20)
        self.assertTrue(data["current_table"][0]["projected"])
        self.assertIn("transfer_budget", data["finances"])
        self.assertIn("tactics", data)

    def test_save_load_roundtrip(self) -> None:
        self.career.set_tactics("4-2-3-1", "Attacking")
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "career.json"
            self.career.save(path)
            payload = json.loads(path.read_text(encoding="utf-8"))
            self.assertEqual(payload["type"], "fm27_manager_career")
            loaded = ManagerCareer.load(path, seed=11)
        self.assertEqual(loaded.season, self.career.season)
        self.assertEqual(loaded.seed, 11)
        self.assertEqual(loaded.manager.club, "Arsenal")
        self.assertEqual(loaded.budget, self.career.budget)
        self.assertEqual(loaded.tactics, {"formation": "4-2-3-1", "mentality": "Attacking"})
        self.assertEqual(len(loaded.world.teams), len(self.career.world.teams))

        report = loaded.advance(seasons=1, transfers=False)[0]
        self.assertEqual(loaded.season, "2027-28")
        self.assertGreaterEqual(report["position"], 1)
        self.assertLessEqual(report["position"], 20)

    def test_advance_records_season_and_reports_table(self) -> None:
        report = self.career.advance(seasons=1, transfers=True)[0]
        self.assertEqual(report["season"], "2026-27")
        self.assertEqual(report["my_club"], "Arsenal")
        self.assertEqual(len(report["table"]), 20)
        self.assertIsNotNone(report["points"])
        self.assertEqual(len(self.career.history), 1)
        self.assertEqual(self.career.season, "2027-28")
        self.assertEqual(self.career.history[0]["position"], report["position"])

    def test_sign_and_sell_change_squad_and_budget(self) -> None:
        candidates = self.career.search_players(position="FW", limit=5)
        self.assertTrue(candidates)
        target = candidates[0]
        before_budget = self.career.budget
        before_elo = self.career.world.teams["Arsenal"].elo
        record = self.career.sign_player(target["name"], target["club"])
        self.assertEqual(record["to"], "Arsenal")
        self.assertEqual(record["fee"], target["value"])
        self.assertLess(self.career.budget, before_budget)
        self.assertIn(
            target["name"],
            [p.name for p in self.career.world.teams["Arsenal"].players],
        )
        self.assertNotIn(
            target["name"],
            [p.name for p in self.career.world.teams[target["club"]].players],
        )
        self.assertNotEqual(self.career.world.teams["Arsenal"].elo, before_elo)

        budget_after_signing = self.career.budget
        sold = self.career.sell_player(target["name"])
        self.assertEqual(sold["from"], "Arsenal")
        self.assertGreater(self.career.budget, budget_after_signing)
        self.assertNotIn(
            target["name"],
            [p.name for p in self.career.world.teams["Arsenal"].players],
        )

    def test_tactics_bonus_is_applied_during_advance(self) -> None:
        self.career.set_tactics("4-3-3", "Attacking")
        bonus = self.career._tactics_bonus()
        self.assertGreater(bonus, 0.0)
        self.career.advance(seasons=1, transfers=False)
        self.assertAlmostEqual(self.career._applied_tactics_bonus, bonus)

    def test_fixtures_cover_every_team(self) -> None:
        fixtures = self.career.fixtures()
        self.assertEqual(len(fixtures), 380)
        teams = {name for row in fixtures for name in (row["home"], row["away"])}
        self.assertEqual(len(teams), 20)
        self.assertEqual(fixtures[0]["matchday"], 1)

    def test_same_seed_reproduces_results(self) -> None:
        other = ManagerCareer.create(
            manager_name="Test Manager",
            club_name="Arsenal",
            countries=["England"],
            seed=11,
        )
        first = self.career.advance(seasons=1, transfers=True)[0]
        second = other.advance(seasons=1, transfers=True)[0]
        self.assertEqual(first["position"], second["position"])
        self.assertEqual(first["points"], second["points"])
        self.assertEqual(first["table"], second["table"])
        self.assertEqual(
            [t["player"] for t in first["transfers"]],
            [t["player"] for t in second["transfers"]],
        )

    def test_save_load_preserves_rng_stream(self) -> None:
        other = ManagerCareer.create(
            manager_name="Test Manager",
            club_name="Arsenal",
            countries=["England"],
            seed=11,
        )
        self.career.advance(seasons=1, transfers=True)
        other.advance(seasons=1, transfers=True)
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "career.json"
            self.career.save(path)
            loaded = ManagerCareer.load(path)
        resumed = loaded.advance(seasons=1, transfers=True)[0]
        straight = other.advance(seasons=1, transfers=True)[0]
        self.assertEqual(resumed["season"], straight["season"])
        self.assertEqual(resumed["position"], straight["position"])
        self.assertEqual(resumed["points"], straight["points"])
        self.assertEqual(resumed["table"], straight["table"])
        self.assertEqual(
            [t["player"] for t in resumed["transfers"]],
            [t["player"] for t in straight["transfers"]],
        )


class GameLogoAssetTests(unittest.TestCase):
    def test_every_bundled_club_has_a_local_crest(self) -> None:
        world = load_world(countries=["England"])
        self.assertGreaterEqual(len(CLUB_LOGOS), len(world.career.teams))
        for name in world.career.teams:
            url = club_logo(name)
            self.assertIsNotNone(url, name)
            path = ASSETS_DIR / url[len("/assets/logos/"):]
            self.assertTrue(path.is_file(), f"missing crest file for {name}: {path}")

    def test_all_leagues_have_a_local_logo(self) -> None:
        world = load_world(countries=["England"])
        for league in world.career._sorted_leagues():
            self.assertIn(league.id, LEAGUE_LOGOS)
            url = league_logo(league.id)
            self.assertIsNotNone(url)
            path = ASSETS_DIR / url[len("/assets/logos/"):]
            self.assertTrue(path.is_file(), f"missing league logo for {league.id}: {path}")


if __name__ == "__main__":
    unittest.main()
