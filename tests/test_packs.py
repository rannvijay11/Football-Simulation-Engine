import unittest

from football_sim.data.packs import load_index, load_pack


class PackTests(unittest.TestCase):
    def test_index_has_major_packs(self):
        idx = load_index()
        league_ids = {x['id'] for x in idx['leagues']}
        comp_ids = {x['id'] for x in idx['competitions']}
        for needed in {
            'epl_2026_27',
            'laliga_2026_27',
            'bundesliga_2026_27',
            'serie_a_2026_27',
            'ligue_1_2026_27',
        }:
            self.assertIn(needed, league_ids)
        for needed in {'ucl_2026_27', 'uel_2026_27'}:
            self.assertIn(needed, comp_ids)
        self.assertTrue(all(str(x.get('season')) == '2026-27' for x in idx['leagues']))
        self.assertTrue(all(str(x.get('season')) == '2026-27' for x in idx['competitions']))

    def test_load_league_pack(self):
        teams, matches, meta = load_pack('league', 'epl_2026_27')
        self.assertEqual(meta['id'], 'epl_2026_27')
        self.assertGreaterEqual(len(teams), 20)
        self.assertTrue(all(t.name for t in teams))

    def test_load_competition_pack(self):
        teams, matches, meta = load_pack('competition', 'ucl_2026_27')
        self.assertEqual(meta['id'], 'ucl_2026_27')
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
