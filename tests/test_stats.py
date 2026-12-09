import math
import unittest

from algorag import stats


class StatsTests(unittest.TestCase):
    def test_bootstrap_is_seeded_and_brackets_mean(self):
        values = [0, 1, 1, 0, 1, 1, 1, 0, 1, 1]
        a = stats.bootstrap_ci(values, 2000, 3)
        self.assertEqual(a, stats.bootstrap_ci(values, 2000, 3))
        self.assertAlmostEqual(a[0], 0.7)
        self.assertLess(a[1], 0.7)
        self.assertGreater(a[2], 0.7)

    def test_mcnemar_exact_known_value(self):
        # 6 discordant pairs all favouring a: p = 2 * (1/2)^6 = 0.03125
        a = [1] * 6 + [1, 0]
        b = [0] * 6 + [1, 0]
        self.assertEqual(stats.mcnemar_exact(a, b), (6, 0, 0.03125))
        self.assertEqual(stats.mcnemar_exact([1, 0], [1, 0])[2], 1.0)

    def test_holm(self):
        adjusted = stats.holm({"a": 0.01, "b": 0.04, "c": 0.03})
        self.assertAlmostEqual(adjusted["a"], 0.03)
        self.assertAlmostEqual(adjusted["c"], 0.06)
        self.assertAlmostEqual(adjusted["b"], 0.06)

    def test_kappa(self):
        self.assertAlmostEqual(stats.cohen_kappa([0, 1, 2, 2], [0, 1, 2, 2], [0, 1, 2]), 1.0)
        # Agreement 0.7; marginals 0.7 and 0.6 give expected 0.54, so kappa = 0.16 / 0.46
        a = [1] * 25 + [1] * 10 + [0] * 5 + [0] * 10
        b = [1] * 25 + [0] * 10 + [1] * 5 + [0] * 10
        self.assertAlmostEqual(stats.cohen_kappa(a, b, [0, 1]), 0.16 / 0.46)
        self.assertAlmostEqual(stats.cohen_kappa([0, 2], [0, 2], [0, 1, 2], "quadratic"), 1.0)

    def test_auroc(self):
        self.assertEqual(stats.auroc([0.1, 0.2, 0.8, 0.9], [0, 0, 1, 1]), 1.0)
        self.assertEqual(stats.auroc([0.5, 0.5], [0, 1]), 0.5)
        self.assertTrue(math.isnan(stats.auroc([1, 2], [1, 1])))

    def test_ndcg(self):
        self.assertAlmostEqual(stats.ndcg([2, 1, 0], [2, 1, 0], 3), 1.0)
        self.assertLess(stats.ndcg([0, 1, 2], [2, 1, 0], 3), 1.0)
        self.assertEqual(stats.ndcg([0, 0], [0, 0], 2), 0.0)



class KrippendorffAlphaTests(unittest.TestCase):
    def test_reproduces_published_example(self):
        """Krippendorff (2011), "Computing Krippendorff's Alpha-Reliability", Section C."""
        from algorag.stats import krippendorff_alpha
        rows = [[1, 2, 3, 3, 2, 1, 4, 1, 2, None, None, None],
                [1, 2, 3, 3, 2, 2, 4, 1, 2, 5, None, 3],
                [None, 3, 3, 3, 2, 3, 4, 2, 2, 5, 1, None],
                [1, 2, 3, 3, 2, 4, 4, 1, 2, 5, 1, None]]
        units = [[x for x in col if x is not None] for col in zip(*rows)]
        self.assertAlmostEqual(krippendorff_alpha(units, "nominal"), 0.743, places=3)
        self.assertAlmostEqual(krippendorff_alpha(units, "ordinal"), 0.815, places=3)
        self.assertAlmostEqual(krippendorff_alpha(units, "interval"), 0.849, places=3)

    def test_perfect_agreement_is_one(self):
        from algorag.stats import krippendorff_alpha
        self.assertAlmostEqual(krippendorff_alpha([[0, 0], [1, 1, 1], [2, 2]], "ordinal"), 1.0)


if __name__ == "__main__":
    unittest.main()
