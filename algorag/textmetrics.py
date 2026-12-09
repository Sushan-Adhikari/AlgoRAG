"""Reference-based text metrics, each defined once and unit-tested (tests/test_core.py).

The order of arguments is always (candidate, reference). Scores are on [0, 1].

* BLEU-4 and chrF: SacreBLEU (Post, 2018); sentence BLEU uses exponential smoothing and effective
  order, so short answers are not forced to zero. The signature of each metric is recorded.
* ROUGE-1, ROUGE-2, ROUGE-L: F1 as defined by Lin (2004). Tokenization follows the reference
  ``rouge-score`` package without stemming: lower-case, every non-alphanumeric character is a
  separator. ROUGE-L uses the longest common subsequence of the two token sequences.
* Embedding cosine: cosine similarity of all-mpnet-base-v2 embeddings (the retrieval encoder).

With several references, each metric takes its maximum over references (computed per metric).
"""

from __future__ import annotations

import re
from collections import Counter

from sacrebleu.metrics import BLEU, CHRF

_BLEU = BLEU(effective_order=True)  # sentence-level: smooth_method="exp" by default
_CHRF = CHRF()
_TOKEN = re.compile(r"[a-z0-9]+")


def bleu_signature() -> str:
    _BLEU.sentence_score("a", ["a"])  # SacreBLEU fixes the signature after the first evaluation
    return str(_BLEU.get_signature())


def chrf_signature() -> str:
    _CHRF.sentence_score("a", ["a"])
    return str(_CHRF.get_signature())


def bleu4(candidate: str, reference: str) -> float:
    return min(1.0, _BLEU.sentence_score(candidate, [reference]).score / 100)


def chrf(candidate: str, reference: str) -> float:
    return min(1.0, _CHRF.sentence_score(candidate, [reference]).score / 100)


def rouge_tokens(text: str) -> list[str]:
    return _TOKEN.findall(text.lower())


def _f1(overlap: int, n_candidate: int, n_reference: int) -> float:
    if overlap == 0 or n_candidate == 0 or n_reference == 0:
        return 0.0
    precision, recall = overlap / n_candidate, overlap / n_reference
    return 2 * precision * recall / (precision + recall)


def rouge_n(candidate: str, reference: str, n: int) -> float:
    c, r = rouge_tokens(candidate), rouge_tokens(reference)
    cg = Counter(tuple(c[i:i + n]) for i in range(len(c) - n + 1))
    rg = Counter(tuple(r[i:i + n]) for i in range(len(r) - n + 1))
    return _f1(sum((cg & rg).values()), sum(cg.values()), sum(rg.values()))


def lcs_length(a: list[str], b: list[str]) -> int:
    previous = [0] * (len(b) + 1)
    for x in a:
        current = [0]
        for j, y in enumerate(b, 1):
            current.append(previous[j - 1] + 1 if x == y else max(previous[j], current[j - 1]))
        previous = current
    return previous[-1]


def rouge_l(candidate: str, reference: str) -> float:
    c, r = rouge_tokens(candidate), rouge_tokens(reference)
    return _f1(lcs_length(c, r), len(c), len(r))


def lexical_scores(candidate: str, references: list[str]) -> dict[str, float]:
    """Each metric's maximum over the references."""
    return {
        "bleu4": max(bleu4(candidate, ref) for ref in references),
        "chrf": max(chrf(candidate, ref) for ref in references),
        "rouge_1": max(rouge_n(candidate, ref, 1) for ref in references),
        "rouge_2": max(rouge_n(candidate, ref, 2) for ref in references),
        "rouge_l": max(rouge_l(candidate, ref) for ref in references),
    }


def embedding_cosines(pairs: list[tuple[str, list[str]]], cache_path, encode) -> list[float]:
    """Max cosine between each candidate and its references. Unit-norm embeddings are cached by the
    SHA-256 of the text (float32, .npz), so re-analysis needs no model; ``encode`` fills any gaps."""
    import hashlib
    from pathlib import Path

    import numpy as np

    cache_path = Path(cache_path)
    cache = {}
    if cache_path.exists():
        with np.load(cache_path) as data:
            cache = dict(zip(data["keys"].tolist(), data["vectors"]))
    key = lambda text: hashlib.sha256(text.encode("utf-8")).hexdigest()  # noqa: E731
    texts = {t for cand, refs in pairs for t in [cand, *refs]}
    missing = sorted(t for t in texts if key(t) not in cache)
    if missing:
        for text, vector in zip(missing, encode(missing)):
            cache[key(text)] = np.asarray(vector, dtype=np.float32)
        keys = sorted(cache)
        cache_path.parent.mkdir(parents=True, exist_ok=True)
        np.savez_compressed(cache_path, keys=np.array(keys), vectors=np.stack([cache[k] for k in keys]))
    return [max(float(cache[key(cand)] @ cache[key(ref)]) for ref in refs) for cand, refs in pairs]
