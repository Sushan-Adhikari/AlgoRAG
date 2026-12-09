import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from evaluation import replay


class ReplayTests(unittest.TestCase):
    def test_historical_alignment_metrics_and_duplicate_pairs(self):
        hashes = replay._read_hashes()
        rows, summary, duplicates = replay.analyze(
            replay._verified_json(replay.DATASET, hashes),
            replay._verified_json(replay.RESPONSES, hashes),
        )
        self.assertEqual((len(rows), summary["distinct_question_strings"]), (179, 170))
        self.assertEqual(
            {(row["primary_v1_row"], int(row["duplicate_v1_rows"])) for row in duplicates},
            {(40, 152), (41, 154), (42, 155), (43, 156), (44, 157),
             (45, 158), (68, 149), (69, 153), (70, 164)},
        )
        for row in rows:
            if row.duplicate_of is not None:
                self.assertEqual(row.question_id, rows[row.duplicate_of - 1].question_id)
        self.assertEqual(summary["positive_sentence_bleu_rows"], 179)
        self.assertAlmostEqual(summary["corpus_bleu_4"], 0.024657642559960724, places=12)
        self.assertAlmostEqual(summary["mean_structure_heuristic"], 0.7620111731843571, places=12)

    def test_rejects_changed_inputs_and_misaligned_rows(self):
        with TemporaryDirectory() as root:
            with patch.object(replay, "ROOT", Path(root)):
                (Path(root) / "tampered.json").write_text(json.dumps([{}]))
                with self.assertRaisesRegex(ValueError, "checksum mismatch"):
                    replay._verified_json("tampered.json", {"tampered.json": "0" * 64})
        with self.assertRaisesRegex(ValueError, "Unaligned query"):
            replay.analyze([{"query": "a"}], [{"query": "b"}])

    def test_question_ids_fold_whitespace_and_canonical_unicode_but_preserve_case(self):
        self.assertEqual(replay.question_id("O(n)  é"), replay.question_id("O(n) e\u0301"))
        self.assertNotEqual(replay.question_id("O(n)"), replay.question_id("o(n)"))
