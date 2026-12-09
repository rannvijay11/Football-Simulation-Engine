import unittest

from football_sim.data.packs import load_index, load_pack


class PackTests(unittest.TestCase):
    def test_index_has_major_packs(self):
        idx = load_index()
        league_ids = {x['id'] for x in idx['leagues']}
        comp_ids = {x['id'] for x in idx['competitions']}
        for needed in {'epl', 'laliga', 'bundesliga', 'serie_a', 'ligue_1'}:
            self.assertIn(needed, league_ids)
        for needed in {'ucl', 'uel', 'uecl'}:
            self.assertIn(needed, comp_ids)

    def test_load_league_pack(self):
        teams, matches, meta = load_pack('league', 'epl')
        self.assertEqual(meta['id'], 'epl')
        self.assertGreaterEqual(len(teams), 20)
        self.assertTrue(all(t.name for t in teams))

    def test_load_competition_pack(self):
        teams, matches, meta = load_pack('competition', 'ucl')
        self.assertEqual(meta['id'], 'ucl')
        self.assertEqual(len(teams), 36)

    def test_alias_pack_has_no_duplicate_teams(self):
        teams, matches, _meta = load_pack('league', 'epl_2026_27')
        names = [team.name for team in teams]
        self.assertEqual(len(names), 20)
        self.assertEqual(len(names), len(set(names)))
        self.assertNotIn('Manchester City', names)
        self.assertTrue(all(team.players for team in teams))
        man_city = next(team for team in teams if team.name == 'Man City')
        self.assertIn('Manchester City', man_city.aliases)
        self.assertTrue(all(match.home in names and match.away in names for match in matches))
