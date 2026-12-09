"""Exact, deterministic retrievers: BM25, dense, hybrid (RRF), and pedagogical reranking.

All search is exhaustive over the corpus (no approximate nearest-neighbour index), so a given
corpus, query and embedding matrix always yield the same ranking. Ties are broken by chunk_id.
"""

from __future__ import annotations

import math
import re
from collections import Counter
from dataclasses import dataclass
from random import Random

import numpy as np

from .mathnorm import normalize, plain_tokens, tokens


class BM25:
    """Okapi BM25 (Robertson et al.) with the common k1=1.2, b=0.75 defaults."""

    def __init__(self, documents: list[list[str]], k1: float = 1.2, b: float = 0.75):
        self.k1, self.b = k1, b
        self.doc_freqs = [Counter(doc) for doc in documents]
        self.doc_len = np.array([len(doc) for doc in documents], dtype=np.float64)
        self.avgdl = float(self.doc_len.mean())
        df = Counter(term for doc in self.doc_freqs for term in doc)
        n = len(documents)
        # Lucene-style non-negative IDF.
        self.idf = {term: math.log(1 + (n - f + 0.5) / (f + 0.5)) for term, f in df.items()}
        self.postings: dict[str, list[tuple[int, int]]] = {}
        for index, freqs in enumerate(self.doc_freqs):
            for term, tf in freqs.items():
                self.postings.setdefault(term, []).append((index, tf))

    def scores(self, query: list[str]) -> np.ndarray:
        out = np.zeros(len(self.doc_freqs), dtype=np.float64)
        norm = self.k1 * (1 - self.b + self.b * self.doc_len / self.avgdl)
        for term, qtf in Counter(query).items():
            idf = self.idf.get(term)
            if idf is None:
                continue
            for index, tf in self.postings[term]:
                out[index] += qtf * idf * tf * (self.k1 + 1) / (tf + norm[index])
        return out


def rank(scores: np.ndarray, ids: list[str], depth: int) -> list[tuple[str, float]]:
    """Top `depth` by score, ties broken by chunk_id for determinism."""
    order = sorted(range(len(ids)), key=lambda i: (-scores[i], ids[i]))[:depth]
    return [(ids[i], float(scores[i])) for i in order]


def rrf(rankings: list[list[tuple[str, float]]], k: int = 60) -> list[tuple[str, float]]:
    """Reciprocal rank fusion (Cormack et al., 2009)."""
    fused: dict[str, float] = {}
    for ranking in rankings:
        for position, (chunk_id, _) in enumerate(ranking, 1):
            fused[chunk_id] = fused.get(chunk_id, 0.0) + 1.0 / (k + position)
    return sorted(fused.items(), key=lambda item: (-item[1], item[0]))


# ---------------------------------------------------------------------------------------------
# Pedagogical reranking. Features are computed from the passage text only; weights were fixed
# before any experiment and are not tuned on the evaluation questions.
# ---------------------------------------------------------------------------------------------
TOPIC_LEXICON = {
    "asymptotic_analysis": ["asymptotic", "bigo", "theta", "omega", "littleo", "grows", "growth",
                            "upper bound", "lower bound", "dominate", "limit", "polynomial", "exponential"],
    "recurrence_relations": ["recurrence", "master theorem", "recursion tree", "substitution",
                             "akra", "bazzi", "t ( n )", "unroll", "characteristic", "homogeneous"],
    "dynamic_programming": ["dynamic programming", "memoiz", "subproblem", "optimal substructure",
                            "table", "longest common", "knapsack", "edit distance", "recurrence"],
    "graph_algorithms": ["graph", "vertex", "vertices", "edge", "shortest path", "dijkstra",
                         "breadth-first", "depth-first", "spanning tree", "bellman", "flow"],
    "np_completeness": ["np-hard", "np-complete", "np", "reduction", "polynomial time", "sat",
                        "certificate", "verifier", "clique", "vertex cover", "hamiltonian"],
    "sorting_algorithms": ["sort", "mergesort", "quicksort", "heapsort", "comparison", "pivot",
                           "insertion sort", "stable", "inversions"],
    "divide_and_conquer": ["divide", "conquer", "recursive", "subproblems", "merge", "split",
                           "karatsuba", "binary search", "recursion"],
}
EXPLANATORY = re.compile(
    r"\b(for example|for instance|consider|suppose|proof|theorem|lemma|definition|therefore|"
    r"thus|hence|because|it follows|we have|we can|in other words|intuitively|observe|note that)\b",
    re.I,
)
EXERCISE = re.compile(
    r"(\(\s?[a-h]\s?\)|\bexercises?\b|\bproblems? for section\b|\bclass problems?\b|"
    r"\bhomework problems?\b|\bexam problems?\b|\bpractice problems?\b|\bdescribe and analyze\b|"
    r"\bdescribe an algorithm\b|\bprove or disprove\b)",
    re.I,
)


def predict_topic(query: str) -> str | None:
    """Keyword topic guess from the query text alone (never from dataset labels)."""
    text = normalize(query)
    counts = {topic: sum(text.count(term) for term in terms) for topic, terms in TOPIC_LEXICON.items()}
    best = max(counts.values())
    winners = [topic for topic, count in counts.items() if count == best]
    return winners[0] if best > 0 and len(winners) == 1 else None


@dataclass(frozen=True)
class PedagogyWeights:
    blend: float = 0.3  # final = (1 - blend) * retrieval + blend * pedagogy (V1's 70/30 split)
    topic: float = 1 / 3
    explanatory: float = 1 / 3
    non_exercise: float = 1 / 3
    explanatory_per_100w_cap: float = 3.0
    exercise_per_100w_cap: float = 2.0


def pedagogy_features(text: str, topic: str | None, w: PedagogyWeights) -> dict[str, float]:
    words = max(1, len(text.split()))
    normalized = normalize(text)
    topic_hit = 0.0
    if topic is not None:
        topic_hit = 1.0 if any(term in normalized for term in TOPIC_LEXICON[topic]) else 0.0
    explanatory = min(1.0, len(EXPLANATORY.findall(text)) * 100 / words / w.explanatory_per_100w_cap)
    exercise = min(1.0, len(EXERCISE.findall(text)) * 100 / words / w.exercise_per_100w_cap)
    score = w.topic * topic_hit + w.explanatory * explanatory + w.non_exercise * (1 - exercise)
    return {"topic_match": topic_hit, "explanatory": explanatory, "exercise": exercise, "pedagogy": score}


def pedagogical_rerank(
    candidates: list[tuple[str, float]], texts: dict[str, str], query: str, w: PedagogyWeights,
) -> list[tuple[str, float, dict]]:
    topic = predict_topic(query)
    top = max(score for _, score in candidates) or 1.0
    rescored = []
    for chunk_id, score in candidates:
        features = pedagogy_features(texts[chunk_id], topic, w)
        final = (1 - w.blend) * score / top + w.blend * features["pedagogy"]
        rescored.append((chunk_id, final, {**features, "retrieval_score": score, "predicted_topic": topic}))
    return sorted(rescored, key=lambda item: (-item[1], item[0]))


class RetrievalSuite:
    """Holds every index needed for the retriever comparison."""

    RETRIEVERS = ("bm25", "bm25_math", "dense", "dense_math", "hybrid", "hybrid_math", "algorag", "random")

    def __init__(self, chunks: list[dict], dense_raw: np.ndarray, dense_math: np.ndarray, encoder,
                 depth: int = 50, rrf_k: int = 60, rerank_pool: int = 30,
                 weights: PedagogyWeights = PedagogyWeights(), seed: int = 20261208):
        self.ids = [chunk["chunk_id"] for chunk in chunks]
        self.texts = {chunk["chunk_id"]: chunk["text"] for chunk in chunks}
        self.bm25_plain = BM25([plain_tokens(chunk["text"]) for chunk in chunks])
        self.bm25_math = BM25([tokens(chunk["text"]) for chunk in chunks])
        self.dense_raw, self.dense_math = dense_raw, dense_math
        self.encoder = encoder  # callable: list[str] -> L2-normalized np.ndarray
        self.depth, self.rrf_k, self.rerank_pool = depth, rrf_k, rerank_pool
        self.weights, self.seed = weights, seed

    def run(self, question_id: str, query: str, k: int) -> dict[str, list[dict]]:
        q_plain, q_math = query, normalize(query)
        bm25 = rank(self.bm25_plain.scores(plain_tokens(q_plain)), self.ids, self.depth)
        bm25_math = rank(self.bm25_math.scores(q_math.split()), self.ids, self.depth)
        q_vectors = self.encoder([q_plain, q_math])
        dense = rank(self.dense_raw @ q_vectors[0], self.ids, self.depth)
        dense_math = rank(self.dense_math @ q_vectors[1], self.ids, self.depth)
        hybrid = rrf([bm25, dense], self.rrf_k)
        hybrid_math = rrf([bm25_math, dense_math], self.rrf_k)
        reranked = pedagogical_rerank(hybrid_math[: self.rerank_pool], self.texts, query, self.weights)
        rng = Random(f"{self.seed}|{question_id}")
        random_ids = sorted(rng.sample(self.ids, k))  # control: k passages unrelated by construction

        def pack(ranking):
            return [{"chunk_id": cid, "rank": r, "score": round(s, 8)} for r, (cid, s) in enumerate(ranking[:k], 1)]

        return {
            "bm25": pack(bm25), "bm25_math": pack(bm25_math), "dense": pack(dense),
            "dense_math": pack(dense_math), "hybrid": pack(hybrid), "hybrid_math": pack(hybrid_math),
            "algorag": [
                {"chunk_id": cid, "rank": r, "score": round(s, 8),
                 "features": {key: (round(v, 6) if isinstance(v, float) else v) for key, v in f.items()}}
                for r, (cid, s, f) in enumerate(reranked[:k], 1)
            ],
            "random": [{"chunk_id": cid, "rank": r, "score": None} for r, cid in enumerate(random_ids, 1)],
        }
