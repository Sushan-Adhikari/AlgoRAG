import json
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

from evaluation.local_run import _cases, _evaluate, _rating_outputs, _status


class LocalRunTests(unittest.TestCase):
    def setUp(self):
        self.case = {
            "question_id": "q-example",
            "query": "Give an O(n) upper bound for scanning an array.",
            "reference": "Scanning the array takes linear time.",
            "topic": "asymptotic_analysis",
            "legacy_rows": [1],
        }
        self.hit = {"id": "test-hit", "content": "Read every element and count one operation per read."}
        self.retriever = Mock()
        self.retriever.retrieve.return_value = [self.hit]
        self.preprocessor = SimpleNamespace(
            extract_query_features=lambda query: {"query_type": "general"},
            preprocess_for_embedding=lambda query: "normalized query",
        )
        self.options = {"model": "local:test"}

    def evaluate(self, condition):
        response = {
            "done": True, "done_reason": "stop", "model": "local:test",
            "message": {"content": "Each element is scanned once, taking Θ(n) time."},
        }
        with patch("evaluation.local_run._ollama", return_value=response):
            return _evaluate(self.case, condition, self.retriever, self.preprocessor, self.options, 1, 10)

    def test_zero_and_few_shot_use_the_same_final_prompt_without_retrieval(self):
        zero_shot = self.evaluate("zero-shot")
        few_shot = self.evaluate("few-shot")
        self.retriever.retrieve.assert_not_called()
        a, b = zero_shot["request"]["messages"], few_shot["request"]["messages"]
        self.assertEqual((a[0], a[-1]), (b[0], b[-1]))
        self.assertEqual([message["role"] for message in b[1:-1]], ["user", "assistant"] * 2)
        self.assertNotIn(self.hit["content"], b[-1]["content"])

    def test_normalized_dense_uses_raw_question_in_prompt(self):
        result = self.evaluate("dense-normalized")
        self.retriever.retrieve.assert_called_once_with(
            "normalized query", query_metadata={"query_type": "general"}, top_k=1, rerank=False,
        )
        self.assertIn(self.case["query"], result["request"]["messages"][-1]["content"])
        self.assertIn(self.hit["content"], result["request"]["messages"][-1]["content"])

    def test_stop_reason_is_required(self):
        self.assertEqual(_status({"done": True, "done_reason": "length"}), "truncated")
        self.assertEqual(_status({"done": True, "done_reason": "stop", "message": {"content": " "}}), "empty_response")
        self.assertEqual(_status({"done": True, "message": {"content": "text"}}), "unclassified_stop")
        self.assertEqual(_status({"done": False}), "incomplete")

    def test_condition_names_are_omitted_from_rating_packets(self):
        records = [self.evaluate("zero-shot"), self.evaluate("few-shot")]
        packet, conditions = _rating_outputs(records, 42, "run")
        rows = [json.loads(line) for line in packet.splitlines()]
        self.assertEqual(len(conditions), 2)
        self.assertEqual({row["answer_id"] for row in rows}, set(conditions))
        self.assertTrue(all("condition" not in row and row["correctness"] is None for row in rows))

    def test_duplicate_questions_keep_original_row_provenance(self):
        row = {
            "query": self.case["query"], "reference_answer": self.case["reference"],
            "metadata": {"topic": self.case["topic"]},
        }
        later = {**row, "query": " " + row["query"] + " ", "reference_answer": "Another reference"}
        cases = _cases(json.dumps([row, later]).encode())
        self.assertEqual(len(cases), 1)
        self.assertEqual(cases[0]["legacy_rows"], [1, 2])
        self.assertEqual(cases[0]["reference"], row["reference_answer"])
