from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from Game.career import ManagerCareer


class GameplayTests(unittest.TestCase):
    def setUp(self) -> None:
        self.career = ManagerCareer.create(
            manager_name="Test Manager",
            club_name="Arsenal",
            countries=["England"],
            seed=11,
        )

    def _cheap_target(self) -> dict:
        budget = self.career.budget
        rows = self.career.search_players(position="FW", limit=200)
        return next(row for row in rows if 0 < row["value"] <= budget // 4)

    def test_day_advances_calendar_and_stores_play_by_play(self) -> None:
        result = self.career.advance_day()
        self.assertEqual(result["date"], "2026-08-08")
        self.assertEqual(result["day"], 1)
        self.assertEqual(len(result["my_matches"]), 1)
        self.assertTrue(self.career.matches)
        match = self.career.matches[0]
        self.assertIn(self.career.manager.club, (match["home"], match["away"]))
        self.assertTrue(match["events"])
        self.assertTrue(all("minute" in event for event in match["events"]))
        kinds = {event["kind"] for event in match["events"]}
        self.assertIn("kickoff", kinds)
        self.assertIn("full_time", kinds)
        shot = next(event for event in match["events"] if event["kind"] == "shot")
        play = next(play for play in match["stats"]["plays"] if play["id"] == shot["play_id"])
        self.assertGreaterEqual(len(play["movements"]), 3)
        self.assertIn(play["movements"][-1]["action"], {"Shot", "Attempt"})
        self.assertGreaterEqual(play["possession_seconds"], 55)
        self.assertGreaterEqual(play["distance_yards"], 0)
        self.assertGreaterEqual(play["xgot"], 0)
        self.assertTrue(any(row["played"] for row in self.career.current_table()))

    def test_day_progression_survives_save_load(self) -> None:
        for _ in range(5):
            self.career.advance_day()
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "career.json"
            self.career.save(path)
            loaded = ManagerCareer.load(path, seed=11)

        self.assertEqual(loaded.day, self.career.day)
        self.assertEqual(loaded.date_label, self.career.date_label)
        self.assertEqual(loaded.calendar, self.career.calendar)
        self.assertEqual(len(loaded.matches), len(self.career.matches))

        expected = [self.career.advance_day()["date"] for _ in range(20)]
        actual = [loaded.advance_day()["date"] for _ in range(20)]
        self.assertEqual(expected, actual)
        expected_results = [m["score"] for m in self.career.matches[: len(actual)]]
        actual_results = [m["score"] for m in loaded.matches[: len(actual)]]
        self.assertEqual(expected_results, actual_results)

    def test_transfer_request_negotiation_and_acceptance(self) -> None:
        target = self._cheap_target()
        opening = int(target["value"] * 0.9)
        offer = self.career.request_transfer(target["name"], target["club"], opening)
        self.assertEqual(offer["status"], "countered")
        self.assertGreater(offer["counter_fee"], opening)
        self.assertEqual(len(self.career.offers), 1)

        result = self.career.respond_offer(offer["id"], "accept_counter")
        self.assertEqual(result["status"], "accepted")
        self.assertEqual(result["record"]["fee"], offer["counter_fee"])
        self.assertIn(
            target["name"],
            [player.name for player in self.career.world.teams["Arsenal"].players],
        )
        self.assertNotIn(
            target["name"],
            [player.name for player in self.career.world.teams[target["club"]].players],
        )

    def test_low_bid_is_rejected_then_can_be_raised(self) -> None:
        target = self._cheap_target()
        offer = self.career.request_transfer(target["name"], target["club"], 1)
        self.assertEqual(offer["status"], "rejected")
        with self.assertRaises(ValueError):
            self.career.respond_offer(offer["id"], "accept_counter")
        raised = self.career.respond_offer(offer["id"], "increase", fee=target["value"])
        self.assertEqual(raised["status"], "accepted")
        self.assertIn(target["name"], [p.name for p in self.career.world.teams["Arsenal"].players])

    def test_listing_sale_records_destination_and_loan_returns(self) -> None:
        squad = self.career.squad()["players"]
        seller = next(p for p in squad if not p["on_loan"])
        self.career.list_player(seller["name"], "transfer", seller["value"])
        buyer = next(
            name
            for name in self.career.world.teams
            if name != "Arsenal" and len(self.career.world.teams[name].players) < 30
        )
        record = self.career.sell_player(seller["name"], buyer)
        self.assertEqual(record["to"], buyer)
        self.assertIn(seller["name"], [p.name for p in self.career.world.teams[buyer].players])
        self.assertIn(buyer, self.career.inbox[0]["body"])
        self.assertFalse(any(row["player"] == seller["name"] for row in self.career.listings))

        target = self._cheap_target()
        loan = self.career.loan_in(target["name"], target["club"], weeks=2)
        self.assertEqual(loan["to_club"], "Arsenal")
        self.assertIn(target["name"], [p.name for p in self.career.world.teams["Arsenal"].players])
        for _ in range(loan["weeks"] * 7 + 1):
            self.career.advance_day()
        self.assertNotIn(target["name"], [p.name for p in self.career.world.teams["Arsenal"].players])
        self.assertIn(target["name"], [p.name for p in self.career.world.teams[target["club"]].players])

    def test_daily_actions_are_limited_and_effective(self) -> None:
        player = self.career.world.teams["Arsenal"].players[0]
        before = player.finishing
        result = self.career.daily_action("training", "attacking")
        self.assertGreater(player.finishing, before)
        self.assertEqual(result["action"], "training")
        with self.assertRaises(ValueError):
            self.career.daily_action("brief")
        self.career.advance_day()
        morale_before = self.career.morale
        self.career.daily_action("brief")
        self.assertGreater(self.career.morale, morale_before)

    def test_tactics_and_lineup_change_forecast(self) -> None:
        self.career.set_tactics("4-3-3", "Balanced")
        balanced = self.career.forecast()
        self.assertIsNotNone(balanced)
        self.career.set_tactics("4-3-3", "Attacking")
        attacking = self.career.forecast()
        self.assertGreater(attacking["attack_multiplier"], balanced["attack_multiplier"])
        self.assertGreater(attacking["defence_weakness_multiplier"], balanced["defence_weakness_multiplier"])
        self.assertNotEqual(attacking["expected_home_goals"], balanced["expected_home_goals"])

        players = sorted(self.career.world.teams["Arsenal"].players, key=lambda p: p.overall)
        weak = [p.name for p in players[:11]]
        strong = [p.name for p in players[-11:]]
        self.career.set_lineup(weak)
        weak_forecast = self.career.forecast()
        self.career.set_lineup(strong)
        strong_forecast = self.career.forecast()
        self.assertNotEqual(weak_forecast["expected_home_goals"], strong_forecast["expected_home_goals"])
        self.assertNotEqual(weak_forecast["expected_away_goals"], strong_forecast["expected_away_goals"])

    def test_real_age_and_market_value_are_kept_from_player_packs(self) -> None:
        player = next(
            p for p in self.career.world.teams["Arsenal"].players
            if p.age is not None and p.market_value
        )
        self.assertEqual(self.career.player_age(player.name), player.age)
        self.assertEqual(self.career.player_value(player), int(player.market_value * 0.85))
        own_row = next(row for row in self.career.squad()["players"] if row["name"] == player.name)
        self.assertEqual(own_row["age"], player.age)
        self.assertFalse(own_row["age_estimated"])

    def test_academy_scouting_and_other_club_views(self) -> None:
        result = self.career.advance_day()
        self.assertEqual(result["academy_intake"], None)
        for _ in range(27):
            result = self.career.advance_day()
        self.assertEqual(len(result["academy_intake"]["prospects"]), 2)
        academy = self.career.academy_view()
        first = academy["prospects"][0]
        promoted = self.career.promote_prospect(first["name"])
        self.assertEqual(promoted["age"], first["age"])
        self.assertIn(first["name"], [p.name for p in self.career.world.teams["Arsenal"].players])

        league = self.career.club_league("Arsenal")
        other = next(name for name in self.career.world.leagues[league["id"]].teams if name != "Arsenal")
        view = self.career.club_view(other)
        self.assertEqual(view["name"], other)
        self.assertTrue(view["players"])
        self.assertTrue(view["personality"])

        report = self.career.scouting_view("England", limit=5)
        self.assertEqual(report["region"], "England")
        self.assertEqual(len(report["shortlist"]), 5)
        self.assertTrue(all("personality" in p and "age_estimated" in p for p in report["shortlist"]))

    def test_dashboard_reports_roster_and_age_data_coverage(self) -> None:
        coverage = self.career.dashboard()["data_quality"]
        self.assertGreater(coverage["clubs"], 0)
        self.assertGreater(coverage["players"], 0)
        self.assertGreater(coverage["known_ages"], 0)
        self.assertLessEqual(coverage["known_ages"], coverage["players"])


if __name__ == "__main__":
    unittest.main()
