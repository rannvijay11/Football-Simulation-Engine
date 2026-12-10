from __future__ import annotations

import hashlib
import json
import tempfile
import unittest
from pathlib import Path

from football_sim.data.models import Player, Team
from football_sim.sim.career import (
    DEFAULT_PROMOTION_SLOTS,
    TIER_ELO_GAP,
    TRANSFER_ELO_CAP,
    Career,
    CareerLeague,
    _available_countries,
    _season_label,
    _strip_season_suffix,
)
from football_sim.utils.rng import make_rng

DATA_DIR = Path(__file__).resolve().parent.parent / "data"


def _players(team: str, quality: float = 1.05) -> list[Player]:
    squad = []
    for position, count in (("GK", 2), ("DF", 4), ("MF", 4), ("FW", 2)):
        for index in range(count):
            squad.append(
                Player(
                    name=f"{team} {position}{index}",
                    position=position,
                    finishing=quality,
                    creativity=quality,
                    defense=quality,
                    pace=quality,
                    stamina=quality,
                    discipline=quality,
                    goalkeeping=quality,
                )
            )
    return squad


def _team(
    name: str,
    elo: float = 1500.0,
    *,
    squad: bool = True,
    quality: float = 1.05,
) -> Team:
    return Team(name=name, elo=elo, players=_players(name, quality) if squad else [])


def _world(seed: int = 3, *, squads: bool = True) -> Career:
    top = [_team(f"Top {index}", 1600 - index * 25, squad=squads) for index in range(8)]
    second = [
        _team(f"Second {index}", 1400 - index * 25, squad=squads) for index in range(8)
    ]
    leagues = [
        CareerLeague(id="top", name="Top League", country="Testland", level=1, teams=[t.name for t in top]),
        CareerLeague(
            id="second",
            name="Second League",
            country="Testland",
            level=2,
            teams=[t.name for t in second],
        ),
    ]
    teams = {team.name: team for team in (*top, *second)}
    return Career(leagues, teams, season=2026, rng=make_rng(seed))


def _varied_world(seed: int = 3) -> Career:
    """A synthetic world where clubs have genuinely different player quality."""
    top = [
        _team(f"Top {index}", 1600 - index * 25, quality=1.20 - index * 0.02)
        for index in range(8)
    ]
    second = [
        _team(f"Second {index}", 1400 - index * 25, quality=1.00 - index * 0.02)
        for index in range(8)
    ]
    leagues = [
        CareerLeague(
            id="top",
            name="Top League",
            country="Testland",
            level=1,
            teams=[team.name for team in top],
        ),
        CareerLeague(
            id="second",
            name="Second League",
            country="Testland",
            level=2,
            teams=[team.name for team in second],
        ),
    ]
    teams = {team.name: team for team in (*top, *second)}
    return Career(leagues, teams, season=2026, rng=make_rng(seed))


def _squad_names(career: Career) -> dict[str, list[str]]:
    return {
        name: sorted(player.name for player in team.players)
        for name, team in career.teams.items()
    }


class CareerSeasonTests(unittest.TestCase):
    def test_season_keeps_every_league_size_and_world_closed(self) -> None:
        career = _world()
        original_teams = set(career.teams)
        record = career.play_season()

        self.assertEqual(career.season, 2027)
        self.assertEqual(record["season"], "2026-27")
        self.assertEqual({league["league_id"]: len(league["table"]) for league in record["leagues"]}, {"top": 8, "second": 8})
        self.assertEqual(set(career.teams), original_teams)
        for league in career.leagues.values():
            self.assertEqual(len(league.teams), 8)
            for name in league.teams:
                self.assertIn(name, career.teams)

    def test_promotion_and_relegation_move_the_same_clubs(self) -> None:
        career = _world()
        record = career.play_season()
        moves = record["promotions"]
        self.assertEqual(len(moves), 1)
        move = moves[0]
        self.assertEqual(move["country"], "Testland")
        self.assertEqual(len(move["relegated"]), move["slots"])
        self.assertEqual(len(move["promoted"]), move["slots"])
        self.assertEqual(move["slots"], DEFAULT_PROMOTION_SLOTS)
        self.assertIn(move["playoff_winner"], move["promoted"])
        self.assertTrue(move["playoff_rounds"])

        top = set(career.leagues["top"].teams)
        second = set(career.leagues["second"].teams)
        for name in move["promoted"]:
            self.assertIn(name, top)
            self.assertNotIn(name, second)
        for name in move["relegated"]:
            self.assertIn(name, second)
            self.assertNotIn(name, top)

    def test_champions_come_from_the_top_of_each_table(self) -> None:
        career = _world()
        record = career.play_season()
        for league in record["leagues"]:
            self.assertEqual(league["champion"], league["table"][0]["team"])
            self.assertTrue(league["champion"])

    def test_multiple_seasons_stay_consistent(self) -> None:
        career = _world()
        sizes = {league_id: len(league.teams) for league_id, league in career.leagues.items()}
        names = set(career.teams)
        for _ in range(4):
            career.play_season(transfers=True, transfer_activity=0.2)
        self.assertEqual(
            {league_id: len(league.teams) for league_id, league in career.leagues.items()},
            sizes,
        )
        self.assertEqual(set(career.teams), names)
        self.assertEqual(len(career.history), 4)
        self.assertEqual(career.season, 2030)
        self.assertEqual(career.season_label, "2030-31")

    def test_same_seed_reproduces_the_same_career(self) -> None:
        first = _world(seed=123)
        second = _world(seed=123)
        first_records = [
            first.play_season(transfers=True, transfer_activity=0.3) for _ in range(2)
        ]
        second_records = [
            second.play_season(transfers=True, transfer_activity=0.3) for _ in range(2)
        ]
        self.assertEqual(
            json.dumps(first_records, sort_keys=True),
            json.dumps(second_records, sort_keys=True),
        )
        self.assertEqual(
            json.dumps(first.to_dict(), sort_keys=True),
            json.dumps(second.to_dict(), sort_keys=True),
        )

    def test_different_seeds_produce_different_results(self) -> None:
        first = _world(seed=1).play_season()
        second = _world(seed=2).play_season()
        self.assertNotEqual(
            json.dumps(first["leagues"], sort_keys=True),
            json.dumps(second["leagues"], sort_keys=True),
        )


class CareerTransferTests(unittest.TestCase):
    def test_transfers_are_optional(self) -> None:
        career = _world()
        before = _squad_names(career)
        record = career.play_season(transfers=False)
        self.assertEqual(record["transfers"], [])
        self.assertEqual(_squad_names(career), before)

    def test_transfers_swap_players_and_keep_squads_sized(self) -> None:
        career = _world()
        sizes = {name: len(team.players) for name, team in career.teams.items()}
        record = career.play_season(transfers=True, transfer_activity=0.5)
        self.assertTrue(record["transfers"])
        self.assertEqual(len(record["transfers"]) % 2, 0)
        for transfer in record["transfers"]:
            self.assertIn(transfer["player"], [p.name for p in career.teams[transfer["to"]].players])
            self.assertNotIn(transfer["player"], [p.name for p in career.teams[transfer["from"]].players])
            self.assertIn("elo_change", transfer)
        self.assertEqual(
            {name: len(team.players) for name, team in career.teams.items()}, sizes
        )

    def test_transfers_require_squads(self) -> None:
        career = _world(squads=False)
        record = career.play_season(transfers=True, transfer_activity=1.0)
        self.assertEqual(record["transfers"], [])

    def test_transfers_change_team_strength(self) -> None:
        career = _varied_world(seed=7)
        before = {name: team.elo for name, team in career.teams.items()}
        records = career._simulate_transfers("2026-27", activity=0.6)

        self.assertTrue(records)
        impactful = [row for row in records if abs(row["elo_change"]) > 0.01]
        self.assertTrue(impactful)
        for row in records:
            self.assertLessEqual(abs(row["elo_change"]), TRANSFER_ELO_CAP + 1e-9)
        moved = {
            name
            for name, team in career.teams.items()
            if abs(team.elo - before[name]) > 1e-9
        }
        self.assertTrue(moved)
        self.assertTrue({row["to"] for row in impactful} & moved)

    def test_transfer_records_are_deterministic(self) -> None:
        first = _varied_world(seed=9)
        second = _varied_world(seed=9)
        self.assertEqual(
            json.dumps(first._simulate_transfers("2026-27", activity=0.4), sort_keys=True),
            json.dumps(second._simulate_transfers("2026-27", activity=0.4), sort_keys=True),
        )

    def test_transfers_alter_the_next_season(self) -> None:
        without = _varied_world(seed=5)
        with_transfers = _varied_world(seed=5)
        without.play_season(transfers=False)
        with_transfers.play_season(transfers=True, transfer_activity=1.0)

        without.rng = make_rng(77)
        with_transfers.rng = make_rng(77)
        plain = without.play_season()
        changed = with_transfers.play_season()
        self.assertNotEqual(
            json.dumps(plain["leagues"], sort_keys=True),
            json.dumps(changed["leagues"], sort_keys=True),
        )


class CareerPersistenceTests(unittest.TestCase):
    def test_save_and_load_roundtrip(self) -> None:
        career = _world(seed=5)
        career.play_season(transfers=True, transfer_activity=0.2)
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "career.json"
            career.save(path)
            payload = json.loads(path.read_text(encoding="utf-8"))
            self.assertEqual(payload["type"], "career_state")
            self.assertEqual(payload["season"], 2027)

            loaded = Career.load(path, rng=make_rng(5))
            self.assertEqual(loaded.season, career.season)
            self.assertEqual(loaded.to_dict(), career.to_dict())

            # Give both worlds the same fresh RNG stream: the next season
            # must then match exactly.
            career.rng = make_rng(99)
            loaded.rng = make_rng(99)
            self.assertEqual(
                json.dumps(career.play_season(), sort_keys=True),
                json.dumps(loaded.play_season(), sort_keys=True),
            )

    def test_state_dict_is_json_serialisable(self) -> None:
        career = _world()
        career.play_season()
        text = json.dumps(career.to_dict())
        self.assertIn("career_state", text)


class CareerPackTests(unittest.TestCase):
    def test_helpers(self) -> None:
        self.assertEqual(_season_label(2026), "2026-27")
        self.assertEqual(_season_label(2029), "2029-30")
        self.assertEqual(_strip_season_suffix("Premier League (2026-27)"), "Premier League")
        self.assertEqual(_strip_season_suffix("LaLiga Hypermotion"), "LaLiga Hypermotion")
        self.assertIn("England", _available_countries(DATA_DIR))

    def test_promotion_slot_configuration(self) -> None:
        career = _world()
        self.assertEqual(career._promotion_slots("England", 1, 2), 3)
        self.assertEqual(career._promotion_slots("England", 3, 4), 4)
        self.assertEqual(career._promotion_slots("Spain", 1, 2), 3)
        self.assertEqual(
            career._promotion_slots("Nowhere", 1, 2), DEFAULT_PROMOTION_SLOTS
        )

    @unittest.skipUnless((DATA_DIR / "index.json").exists(), "bundled packs missing")
    def test_english_pyramid_builds_and_leaves_packs_untouched(self) -> None:
        pack_dirs = [
            DATA_DIR / "leagues" / name
            for name in (
                "epl_2026_27",
                "championship_2026_27",
                "league_one_2026_27",
                "league_two_2026_27",
            )
        ]

        def digest() -> str:
            hasher = hashlib.sha256()
            for folder in pack_dirs:
                for name in ("teams.csv", "players.csv", "meta.json"):
                    path = folder / name
                    if path.exists():
                        hasher.update(path.read_bytes())
            return hasher.hexdigest()

        before = digest()
        career = Career.from_packs(countries=["England"], data_dir=DATA_DIR, rng=make_rng(4))
        self.assertEqual(career.season, 2026)
        self.assertEqual(career.season_label, "2026-27")
        self.assertTrue(
            all(league.id.endswith("_2026_27") for league in career._sorted_leagues())
        )
        self.assertEqual(
            [league.level for league in career._sorted_leagues()], [1, 2, 3, 4]
        )
        self.assertEqual(
            [league.name for league in career._sorted_leagues()],
            ["Premier League", "EFL Championship", "EFL League One", "EFL League Two"],
        )
        levels: dict[int, list[float]] = {}
        for league in career._sorted_leagues():
            levels[league.level] = [career.teams[name].elo for name in league.teams]
            self.assertEqual(len(league.teams), 20 if league.level == 1 else 24)
        average = {level: sum(values) / len(values) for level, values in levels.items()}
        self.assertGreater(average[1], average[2])
        self.assertGreater(average[2], average[3])
        self.assertGreater(average[3], average[4])
        self.assertAlmostEqual(average[1] - average[2], TIER_ELO_GAP, delta=10.0)

        window = career._simulate_transfers("2026-27", activity=0.1)
        self.assertTrue(any(abs(row["elo_change"]) > 0.01 for row in window))

        career.play_season(transfers=True, transfer_activity=0.05)
        with tempfile.TemporaryDirectory() as tmp:
            career.save(Path(tmp) / "career.json")
        self.assertEqual(digest(), before)

    @unittest.skipUnless((DATA_DIR / "index.json").exists(), "bundled packs missing")
    def test_unknown_country_raises(self) -> None:
        with self.assertRaises(ValueError):
            Career.from_packs(countries=["Atlantis"], data_dir=DATA_DIR)


class CareerSummaryTests(unittest.TestCase):
    def test_summary_and_countries(self) -> None:
        career = _world()
        summary = career.summary()
        self.assertEqual(summary["season"], "2026-27")
        self.assertEqual(summary["teams"], 16)
        self.assertEqual(summary["countries"], ["Testland"])
        self.assertEqual(len(summary["leagues"]), 2)
        self.assertEqual(summary["seasons_played"], 0)


if __name__ == "__main__":
    unittest.main()
