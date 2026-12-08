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
