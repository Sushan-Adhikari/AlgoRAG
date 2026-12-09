import unittest

from evaluation.metrics import compute_bleu_score, compute_rouge_scores, corpus_bleu


class MeasurementRegressions(unittest.TestCase):
    def test_identical_bleu_via_public_wrapper(self):
        text = "The recurrence has two recursive calls."
        self.assertAlmostEqual(compute_bleu_score(text, text), 1.0)

    def test_rouge_precision_and_recall_use_correct_denominators(self):
        scores = compute_rouge_scores("match extra extra extra", "match")
        self.assertEqual(scores["rouge1_p"], 0.25)
        self.assertEqual(scores["rouge1_r"], 1.0)

    def test_bleu_handles_short_empty_and_smoothed_fourth_order(self):
        self.assertAlmostEqual(compute_bleu_score("proof text", "proof text"), 1.0)
        self.assertEqual(compute_bleu_score("", "proof text"), 0.0)
        self.assertAlmostEqual(compute_bleu_score("the cat sat here", "the cat sat there"), 0.125 ** 0.25)
        corpus_score, signature = corpus_bleu(["the cat sat here"], ["the cat sat there"])
        self.assertAlmostEqual(corpus_score, 0.125 ** 0.25)
        self.assertIn("eff:no", signature)
        with self.assertRaises(ValueError):
            corpus_bleu(["the cat sat here"], [])


if __name__ == "__main__":
    unittest.main()
