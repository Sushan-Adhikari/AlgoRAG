"""Unit tests for the AlgoRAG core (no network, no models)."""

import json
import tempfile
import unittest
from pathlib import Path

import numpy as np

from algorag import corpus, mathnorm, prompts, retrieval
from algorag.llm import Cache, ChatClient, request_key
from algorag.pipeline import question_id

ROOT = Path(__file__).resolve().parents[1]
DATASET = ROOT / "evaluation/test_datasets/exam_questions/evaluation_dataset.json"


class MathNormTests(unittest.TestCase):
    def test_equivalent_notations_collapse(self):
        forms = ["Θ(n log n)", r"\Theta(n \log n)", "Theta(nlogn)", "big-theta(n log n)"]
        self.assertEqual(len({mathnorm.normalize(f) for f in forms}), 1)

    def test_superscripts_and_carets(self):
        self.assertEqual(mathnorm.normalize("n²"), mathnorm.normalize("n^2"))
        self.assertEqual(mathnorm.normalize("n^{2}"), mathnorm.normalize("n^2"))

    def test_relations_and_subscripts(self):
        self.assertEqual(mathnorm.normalize("f(n) ≤ c·g(n), n ≥ n₀"),
                         mathnorm.normalize(r"f(n) \le c \cdot g(n), n \geq n0"))

    def test_big_o_vs_little_o_kept_distinct(self):
        self.assertIn("bigo", mathnorm.normalize("O(n)"))
        self.assertIn("littleo", mathnorm.normalize("o(n)"))
        self.assertNotIn("bigo", mathnorm.normalize("o(n)"))
        self.assertNotIn("bigo", mathnorm.normalize("Solve for n"))

    def test_coefficients_split(self):
        self.assertEqual(mathnorm.normalize("2T(n/2)"), "2 t ( n / 2 )")

    def test_plain_tokens_do_no_math_handling(self):
        self.assertEqual(mathnorm.plain_tokens("Θ(n log n)"), ["n", "log", "n"])


class CorpusTests(unittest.TestCase):
    def test_mathtime_remap_only_touches_mathtime_fonts(self):
        self.assertEqual(corpus._remap_span("MT2SYT", "x D y C z"), "x = y + z")
        self.assertEqual(corpus._remap_span("MT2SYT", "n 2 N"), "n ∈ N")
        self.assertEqual(corpus._remap_span("MT2MIT", ".P.n//"), "(P(n))")
        self.assertEqual(corpus._remap_span("MT2SYS", "!x"), "−x")
        self.assertEqual(corpus._remap_span("MT2MIT", "‚.nä/ D -.g/"), "Θ(n!) D Ω(g)")
        self.assertEqual(corpus._remap_span("MT2EXA", "X"), "Σ")
        self.assertEqual(corpus._remap_span("MT2SYS", "!1"), "→∞")
        self.assertEqual(corpus._remap_span("NimbusRomNo9L-Regu", "x D y C z"), "x D y C z")

    def test_superscripts_are_marked_from_geometry(self):
        def span(text, size=10.9, y=241.8, font="NimbusRomNo9L-Regu"):
            return {"text": text, "size": size, "origin": (0.0, y), "font": font}
        line = [span("guess that"), span(" 4", font="MT2MIT"), span("x", 8.0, 237.9, "MT2MIS"),
                span(" "), span("D", font="MT2SYT"), span(" O.2", font="MT2MIT"),
                span("x", 8.0, 237.9, "MT2MIS"), span("/", font="MT2MIT")]
        self.assertEqual(corpus._line_text(line), "guess that 4^x = O(2^x)")
        # multi-character exponents are braced; a subscript (lowered baseline) is not an exponent
        self.assertEqual(corpus._line_text([span("2"), span("n", 7, 238), span("−1", 7, 238)]), "2^{n−1}")
        self.assertEqual(corpus._line_text([span("a"), span("i", 7, 244)]), "ai")
        # primes are marks, not exponents; a full-size span at a raised baseline is not a superscript
        self.assertEqual(corpus._line_text([span("G"), span("′", 7, 238)]), "G′")
        self.assertEqual(corpus._line_text([span("x"), span("y", 10.9, 238)]), "xy")

    def test_other_tex_math_fonts_and_unmapped_glyphs(self):
        self.assertEqual(corpus._remap_span("stmary10", "u\x01v"), "u→v")
        self.assertEqual(corpus._remap_span("CMEX10", "\x00n\x01"), "(n)")
        self.assertEqual(corpus._remap_span("MathDesign-CH-Regular-Ex", "\x01"), ")")
        self.assertEqual(corpus.clean_text("a\uf8ef\x02\x87 b"), "a b")

    def test_clean_text(self):
        self.assertEqual(corpus.clean_text("ﬁnd  the\nﬂow “mcs” — 2015/5/18 — 1:43 — page 12 — #20 x"), "find the flow x")

    def test_chunking_windows_overlap_and_pages(self):
        pages = [{"page": 1, "text": " ".join(f"a{i}" for i in range(7))},
                 {"page": 2, "text": " ".join(f"b{i}" for i in range(6))}]
        chunks = corpus.chunk_pages("src", pages, size=5, overlap=2)
        self.assertEqual([c["word_start"] for c in chunks], [0, 3, 6, 9])
        self.assertEqual(chunks[0]["text"].split()[-2:], chunks[1]["text"].split()[:2])
        self.assertEqual((chunks[1]["page_start"], chunks[1]["page_end"]), (1, 2))
        self.assertEqual(chunks[-1]["text"].split()[-1], "b5")
        again = corpus.chunk_pages("src", pages, size=5, overlap=2)
        self.assertEqual([c["chunk_id"] for c in chunks], [c["chunk_id"] for c in again])

    def test_chunking_rejects_bad_overlap(self):
        with self.assertRaises(ValueError):
            corpus.chunk_pages("s", [{"page": 1, "text": "a b"}], size=3, overlap=3)

    def test_fetch_refuses_wrong_digest(self):
        with tempfile.TemporaryDirectory() as tmp:
            source = corpus.SOURCES[0]
            (Path(tmp) / f"{source.source_id}.pdf").write_bytes(b"not the book")
            with self.assertRaises(ValueError):
                corpus.fetch(source, Path(tmp))


class RetrievalTests(unittest.TestCase):
    DOCS = {
        "d1": "the master theorem solves divide and conquer recurrences such as t(n) = 2t(n/2) + n",
        "d2": "dijkstra's algorithm computes shortest paths in a graph with nonnegative edge weights",
        "d3": "exercises (a) (b) (c) describe and analyze an algorithm prove or disprove",
        "d4": "for example consider the recurrence; by the master theorem we have theta(n log n) therefore",
    }

    def test_bm25_prefers_matching_document(self):
        ids = sorted(self.DOCS)
        bm25 = retrieval.BM25([mathnorm.plain_tokens(self.DOCS[i]) for i in ids])
        ranking = retrieval.rank(bm25.scores(mathnorm.plain_tokens("shortest paths graph")), ids, 2)
        self.assertEqual(ranking[0][0], "d2")

    def test_rank_ties_broken_by_id(self):
        ranking = retrieval.rank(np.array([1.0, 1.0, 2.0]), ["b", "a", "c"], 3)
        self.assertEqual([cid for cid, _ in ranking], ["c", "a", "b"])

    def test_rrf_matches_definition(self):
        fused = dict(retrieval.rrf([[("x", 9), ("y", 8)], [("y", 5), ("z", 4)]], k=60))
        self.assertAlmostEqual(fused["y"], 1 / 62 + 1 / 61)
        self.assertAlmostEqual(fused["x"], 1 / 61)
        self.assertAlmostEqual(fused["z"], 1 / 62)

    def test_predict_topic_uses_query_text_only(self):
        self.assertEqual(retrieval.predict_topic("Solve the recurrence with the Master Theorem"), "recurrence_relations")
        self.assertIsNone(retrieval.predict_topic("hello world"))

    def test_pedagogy_features_are_computed_and_discriminative(self):
        w = retrieval.PedagogyWeights()
        explanatory = retrieval.pedagogy_features(self.DOCS["d4"], "recurrence_relations", w)
        exercise = retrieval.pedagogy_features(self.DOCS["d3"], "recurrence_relations", w)
        self.assertGreater(explanatory["pedagogy"], exercise["pedagogy"])
        self.assertEqual(exercise["exercise"], 1.0)
        self.assertEqual(explanatory["topic_match"], 1.0)

    def test_rerank_can_change_order(self):
        texts = {"ex": self.DOCS["d3"], "ok": self.DOCS["d4"]}
        reranked = retrieval.pedagogical_rerank([("ex", 1.0), ("ok", 0.9)], texts,
                                                "Solve the recurrence by the master theorem", retrieval.PedagogyWeights())
        self.assertEqual(reranked[0][0], "ok")

    def test_suite_random_control_is_deterministic(self):
        chunks = [{"chunk_id": f"c{i}", "text": f"word{i} graph"} for i in range(20)]
        mat = np.eye(20, 4, dtype=np.float32)
        enc = lambda texts: np.ones((len(texts), 4), dtype=np.float32) / 2
        suite = retrieval.RetrievalSuite(chunks, mat, mat, enc, depth=10, rerank_pool=5)
        a, b = suite.run("q-1", "graph", 4), suite.run("q-1", "graph", 4)
        self.assertEqual(a, b)
        self.assertEqual(set(a), set(retrieval.RetrievalSuite.RETRIEVERS))
        self.assertNotEqual(a["random"], suite.run("q-2", "graph", 4)["random"])
        self.assertTrue(all(len(v) == 4 for v in a.values()))


class PromptTests(unittest.TestCase):
    def test_demonstrations_absent_from_evaluation_set(self):
        rows = json.loads(DATASET.read_text())
        test_ids = {question_id(r["query"]) for r in rows}
        test_tokens = [set(mathnorm.tokens(r["query"])) for r in rows]
        for demo_q, _ in prompts.DEMONSTRATIONS:
            self.assertNotIn(question_id(demo_q), test_ids)
            demo = set(mathnorm.tokens(demo_q))
            worst = max(len(demo & t) / len(demo | t) for t in test_tokens)
            # Template words ("Solve T(n) = ...") are shared with some test items; the threshold
            # rejects near-copies. Nearest neighbours are reported in the paper's appendix.
            self.assertLess(worst, 0.7, demo_q)

    def test_conditions_share_system_prompt_and_question(self):
        passage = {"source_id": "mcs", "page_start": 3, "text": "some passage"}
        closed = prompts.generation_messages("Q?", None, False)
        rag = prompts.generation_messages("Q?", [passage], False)
        few = prompts.generation_messages("Q?", None, True)
        self.assertEqual(closed[0], rag[0])
        self.assertEqual(closed[0], few[0])
        self.assertTrue(rag[-1]["content"].endswith("Question: Q?"))
        self.assertEqual(closed[-1]["content"], "Question: Q?")
        self.assertEqual(few[-1], closed[-1])
        self.assertEqual(len(few), 2 + 2 * len(prompts.DEMONSTRATIONS))
        self.assertIn("some passage", rag[-1]["content"])

    def test_judge_prompt_contains_all_references_answers_and_rubric(self):
        msgs = prompts.answer_judge_messages("Q", ["ref one", "ref two"], [("A", "ans a"), ("B", "ans b")])
        body = msgs[1]["content"]
        self.assertIn("(1) ref one", body)
        self.assertIn("(2) ref two", body)
        self.assertIn("Answer A:\n<<<\nans a\n>>>", body)
        self.assertIn("Answer B:", body)
        for criterion in prompts.RUBRIC_CRITERIA:
            self.assertIn(criterion, body)
        self.assertEqual(len(prompts.RUBRIC_CRITERIA), 6)
        # The judge never sees which system produced an answer.
        for name in ("closed_book", "random_context", "hybrid_math", "bm25", "algorag", "deepseek", "gemma"):
            self.assertNotIn(name, body)

    def test_passage_prompt_labels(self):
        msgs = prompts.passage_judge_messages("Q", [("P1", "alpha"), ("P2", "beta")])
        self.assertIn("Passage P1:\n<<<\nalpha\n>>>", msgs[1]["content"])
        self.assertIn("labelled P1, P2", msgs[1]["content"])


class CacheTests(unittest.TestCase):
    def test_request_key_is_order_independent(self):
        self.assertEqual(request_key({"a": 1, "b": [1, 2]}), request_key({"b": [1, 2], "a": 1}))

    def test_cache_keeps_only_ok_records_on_reload(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "c.jsonl"
            cache = Cache(path)
            cache.put({"key": "k1", "status": "error"})
            cache.put({"key": "k2", "status": "ok", "response_text": "x"})
            reloaded = Cache(path)
            self.assertIsNone(reloaded.get("k1"))
            self.assertEqual(reloaded.get("k2")["response_text"], "x")

    def test_request_bodies(self):
        ollama = ChatClient("ollama", "m", extra={"options": {"num_ctx": 4096}})
        body = ollama.request_body([{"role": "user", "content": "hi"}], 0.0, 10, 42)
        self.assertEqual(body["options"], {"temperature": 0.0, "num_predict": 10, "num_ctx": 4096, "seed": 42})
        self.assertFalse(body["think"])

    def test_select_current_ignores_stale_records(self):
        from algorag.pipeline import select_current

        current = {"messages": [{"role": "user", "content": "new passages"}]}
        stale = {"messages": [{"role": "user", "content": "old passages"}]}
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "g.jsonl"
            cache = Cache(path)
            cache.put({"key": request_key(stale), "status": "ok", "response_text": "stale"})
            selected = select_current(path, {("q", "dense"): (current, {})})
            self.assertEqual(selected, {})  # an answer to an older request is never used
            cache.put({"key": request_key(current), "status": "ok", "response_text": "fresh"})
            selected = select_current(path, {("q", "dense"): (current, {})})
            self.assertEqual(selected[("q", "dense")]["response_text"], "fresh")



class TextMetricTests(unittest.TestCase):
    """The v1 bugs were a wrong key (BLEU always 0) and swapped arguments; these pin both down."""

    def test_identical_texts_score_one(self):
        from algorag import textmetrics as t
        text = "The recurrence solves to Theta(n log n) by the master theorem."
        for score in (t.bleu4(text, text), t.chrf(text, text), t.rouge_n(text, text, 1),
                      t.rouge_n(text, text, 2), t.rouge_l(text, text)):
            self.assertAlmostEqual(score, 1.0)

    def test_disjoint_texts_score_zero(self):
        from algorag import textmetrics as t
        self.assertEqual(t.rouge_n("alpha beta", "gamma delta", 1), 0.0)
        self.assertEqual(t.rouge_l("alpha beta", "gamma delta"), 0.0)
        self.assertLess(t.bleu4("alpha beta gamma delta", "epsilon zeta eta theta"), 0.05)

    def test_rouge_matches_hand_computation(self):
        from algorag import textmetrics as t
        cand, ref = "the cat was on the mat", "the cat sat on the mat"
        self.assertAlmostEqual(t.rouge_n(cand, ref, 1), 5 / 6)      # 5 of 6 unigrams shared
        self.assertAlmostEqual(t.rouge_n(cand, ref, 2), 3 / 5)      # 3 of 5 bigrams shared
        # Lin (2004), Section 3.1: LCS("police killed the gunman", ...) is 3 and 2
        self.assertEqual(t.lcs_length("police killed the gunman".split(), "police kill the gunman".split()), 3)
        self.assertEqual(t.lcs_length("police killed the gunman".split(), "the gunman kill police".split()), 2)
        self.assertAlmostEqual(t.rouge_l("police kill the gunman", "police killed the gunman"), 0.75)
        self.assertEqual(t.rouge_tokens("Theta(n^2), O(n)"), ["theta", "n", "2", "o", "n"])

    def test_bleu_argument_order_matters(self):
        from algorag import textmetrics as t
        short, long_ = "the cat", "the cat sat on the mat today"
        # the brevity penalty applies to a short candidate, not to a short reference
        self.assertLess(t.bleu4(short, long_), t.bleu4(long_, short))

    def test_multiple_references_take_the_best(self):
        from algorag import textmetrics as t
        scores = t.lexical_scores("n log n", ["completely unrelated words", "n log n"])
        self.assertAlmostEqual(scores["rouge_l"], 1.0)



class JudgeFamilyTests(unittest.TestCase):
    """A judge must never grade answers from its own model family (self-preference bias)."""

    def test_every_model_declares_a_family(self):
        from algorag.pipeline import config
        cfg = config()
        for spec in [*cfg["generation"]["generators"].values(), *cfg["judging"]["judges"].values()]:
            self.assertTrue(spec.get("family"))

    def test_default_generators_exclude_the_judges_family(self):
        from algorag.pipeline import config, judgeable_generators
        cfg = config()
        for judge, spec in cfg["judging"]["judges"].items():
            for g in judgeable_generators(judge):
                self.assertNotEqual(cfg["generation"]["generators"][g]["family"], spec["family"])
        self.assertNotIn("deepseek", judgeable_generators("deepseek"))

    def test_own_family_request_is_refused(self):
        from algorag.pipeline import answer_judge_requests, judge_client
        client, spec = judge_client("deepseek", require_key=False)
        with self.assertRaises(ValueError):
            answer_judge_requests(client, spec, "deepseek", ["deepseek"], limit=1)



class HumanValidationTests(unittest.TestCase):
    def test_form_export_round_trip(self):
        """A Google Forms CSV export is read back into labels and scored against a judge."""
        import csv
        import json
        import tempfile
        from pathlib import Path
        from unittest import mock

        from algorag import human
        from algorag.analysis import human_validation

        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            key = {f"H00{i}": {"generator": "gemma", "question_id": f"q{i}", "condition": "dense", "primary_score": 2}
                   for i in (1, 2, 3)}
            (tmp / "key.json").write_text(json.dumps({"items": key}))
            header = ["Timestamp", "Rater code", "Background"]
            for i in (1, 2, 3):
                header += [f"H00{i} grade", f"H00{i} reference answer", f"H00{i} comment (optional)"]
            raters = {"ab": ["2 = Correct", "1 = Partially correct", "0 = Incorrect"],
                      "CD": ["2 = Correct", "1 = Partially correct", "1 = Partially correct"]}
            with (tmp / "set1.csv").open("w", newline="", encoding="utf-8") as handle:
                writer = csv.writer(handle)
                writer.writerow(header)
                passed = "I have passed a university course on algorithms"
                rows = [("TEST", passed, ["0 = Incorrect"] * 3), ("ab", passed, raters["ab"]),
                        ("EF", "Neither", ["2 = Correct"] * 3), ("CD", passed, raters["CD"])]
                for rater, background, grades in rows:
                    row = ["2026/12/09 10:00:00", rater, background]
                    for g in grades:
                        row += [g, "Looks correct", ""]
                    writer.writerow(row)
            with mock.patch.object(human, "HUMAN", tmp), mock.patch("algorag.human.write_jsonl") as write, \
                    mock.patch("algorag.human.write_json") as write_json:
                human.import_responses([str(tmp / "set1.csv")])
                labels = write.call_args.args[1]
                written = {call.args[0].name: call.args[1] for call in write_json.call_args_list}
            self.assertEqual(len(labels), 6)  # TEST skipped, the rater without the course excluded
            self.assertEqual({r["rater"] for r in labels}, {"R1", "R2"})  # no initials in the labels
            self.assertEqual([r["score"] for r in labels if r["rater"] == "R1"], [2, 1, 0])
            self.assertEqual(written["rater_codes.local.json"], {"AB": "R1", "CD": "R2"})
            self.assertEqual(written["import_summary.json"],
                             {"responses": 4, "skipped_test": 1, "excluded_background": 1, "raters": 2})
            judge = {("gemma", f"q{i}", "dense"): {"score": s} for i, s in ((1, 2), (2, 1), (3, 0))}
            result = human_validation(labels, {"openai": judge})
            self.assertEqual(result["n_items"], 3)
            self.assertEqual(result["n_raters"], 2)
            self.assertEqual(result["judges"]["openai"]["majority_agreement_correct"], 1.0)
            self.assertGreater(result["alpha_ordinal"], 0.5)



class BlindingDetectorTests(unittest.TestCase):
    def test_detects_references_to_the_passages_but_not_array_indexing(self):
        from algorag.analysis import PASSAGE_REFERENCE as pattern
        for text in ["see [3] for the table", "The provided text says", "as suggested by the context.",
                     "from the provided material", "the passages cover recurrences"]:
            self.assertTrue(pattern.search(text), text)
        for text in ["DP[1] = 1", "m[1][2]=6000", "$x[2]$", "in the context of graph theory", "L[1][n]"]:
            self.assertFalse(pattern.search(text), text)



class DotenvTests(unittest.TestCase):
    def test_inline_comments_and_quotes(self):
        import os
        import tempfile
        from pathlib import Path
        from unittest import mock

        from algorag.llm import load_dotenv
        text = ("# comment\nA_KEY=        # explanation\nB_KEY=abc # note\nC_KEY=\"x # y\"\n"
                "D_KEY='q'\nE_KEY=plain\n")
        with tempfile.TemporaryDirectory() as tmp, mock.patch.dict(os.environ, {}, clear=True):
            path = Path(tmp) / ".env"
            path.write_text(text)
            load_dotenv(path)
            self.assertNotIn("A_KEY", os.environ)  # empty value: left unset, not set to the comment
            self.assertEqual(os.environ["B_KEY"], "abc")
            self.assertEqual(os.environ["C_KEY"], "x # y")
            self.assertEqual(os.environ["D_KEY"], "q")
            self.assertEqual(os.environ["E_KEY"], "plain")



class ProvenanceTests(unittest.TestCase):
    def test_summary_counts_only_successful_requests(self):
        import json
        import tempfile
        from pathlib import Path
        from unittest import mock

        from algorag import provenance
        with tempfile.TemporaryDirectory() as tmp:
            src, out = Path(tmp) / "mistral.jsonl", Path(tmp) / "prov.jsonl"
            src.write_text("\n".join(json.dumps(r) for r in (
                {"status": "ok", "response_id": "a"}, {"status": "ok", "response_id": "b"},
                {"status": "error", "response_id": None})) + "\n")
            out.write_text(json.dumps({"id": "a", "provider_name": "DeepInfra", "model": "m"}) + "\n")
            with mock.patch.object(provenance, "SOURCES", [src]), mock.patch.object(provenance, "OUT", out):
                summary = provenance.summary()
        self.assertEqual(summary["mistral.jsonl"]["requests"], 2)
        self.assertEqual(summary["mistral.jsonl"]["checked"], 1)
        self.assertEqual(summary["mistral.jsonl"]["providers"], {"DeepInfra": 1})


if __name__ == "__main__":
    unittest.main()
