import math
import random
import unittest

from football_sim.ratings.poisson import (
    build_score_distribution,
    build_score_matrix,
    dixon_coles_tau,
    poisson_pmf,
)


class PoissonTests(unittest.TestCase):
    def test_pmf_sums_to_one(self):
        for lam in (0.2, 0.8, 1.35, 2.5, 4.0):
            total = sum(poisson_pmf(k, lam) for k in range(60))
            self.assertAlmostEqual(total, 1.0, places=6)

    def test_pmf_zero_mean(self):
        self.assertEqual(poisson_pmf(0, 0.0), 1.0)
        self.assertEqual(poisson_pmf(1, 0.0), 0.0)

    def test_tau_is_one_for_other_scores(self):
        self.assertEqual(dixon_coles_tau(2, 1, 1.4, 1.1, -0.05), 1.0)
        self.assertEqual(dixon_coles_tau(3, 3, 1.4, 1.1, -0.05), 1.0)

    def test_score_matrix_is_normalised(self):
        matrix = build_score_matrix(1.6, 1.1, rho=-0.05)
        total = sum(sum(row) for row in matrix)
        self.assertAlmostEqual(total, 1.0, places=9)
        self.assertTrue(all(p >= 0 for row in matrix for p in row))

    def test_score_distribution_outcomes_sum_to_one(self):
        distribution = build_score_distribution(1.5, 1.2, rho=-0.05)
        home, draw, away = distribution.outcome_probabilities()
        self.assertAlmostEqual(home + draw + away, 1.0, places=9)

    def test_sampling_is_reproducible(self):
        distribution = build_score_distribution(1.4, 1.1, rho=-0.05)
        first = [distribution.sample(random.Random(123)) for _ in range(20)]
        second = [distribution.sample(random.Random(123)) for _ in range(20)]
        self.assertEqual(first, second)

    def test_expected_score_matches_lambda(self):
        lam_home, lam_away = 1.7, 1.0
        distribution = build_score_distribution(lam_home, lam_away, rho=0.0)
        expected_home = sum(x * p for (x, _), p in zip(distribution.scores, distribution.probs))
        expected_away = sum(y * p for (_, y), p in zip(distribution.scores, distribution.probs))
        # The matrix is truncated at MAX_GOALS, so the expected value is a
        # tiny amount below lambda rather than exactly equal.
        self.assertAlmostEqual(expected_home, lam_home, places=4)
        self.assertAlmostEqual(expected_away, lam_away, places=4)


if __name__ == "__main__":
    unittest.main()
