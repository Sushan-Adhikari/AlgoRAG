"""Small, dependency-light statistics used by the analysis (all deterministic given a seed)."""

from __future__ import annotations

import math
from collections.abc import Sequence

import numpy as np


def bootstrap_ci(values: Sequence[float], resamples: int, seed: int, level: float = 0.95) -> tuple[float, float, float]:
    """Mean and percentile bootstrap CI over independent units (here: questions)."""
    x = np.asarray(values, dtype=np.float64)
    if x.size == 0:
        return (math.nan, math.nan, math.nan)
    rng = np.random.default_rng(seed)
    idx = rng.integers(0, x.size, size=(resamples, x.size))
    means = x[idx].mean(axis=1)
    alpha = (1 - level) / 2
    return float(x.mean()), float(np.quantile(means, alpha)), float(np.quantile(means, 1 - alpha))


def paired_bootstrap_diff(a: Sequence[float], b: Sequence[float], resamples: int, seed: int) -> tuple[float, float, float]:
    """Mean of a - b with a percentile CI, resampling paired questions."""
    if len(a) != len(b):
        raise ValueError("paired samples must have equal length")
    return bootstrap_ci(np.asarray(a, float) - np.asarray(b, float), resamples, seed)


def mcnemar_exact(a: Sequence[int], b: Sequence[int]) -> tuple[int, int, float]:
    """Exact two-sided McNemar test on paired binary outcomes. Returns (a only, b only, p)."""
    a_only = sum(1 for x, y in zip(a, b) if x and not y)
    b_only = sum(1 for x, y in zip(a, b) if y and not x)
    n = a_only + b_only
    if n == 0:
        return a_only, b_only, 1.0
    k = min(a_only, b_only)
    tail = sum(math.comb(n, i) for i in range(k + 1)) / 2 ** n
    return a_only, b_only, min(1.0, 2 * tail)


def holm(pvalues: dict[str, float]) -> dict[str, float]:
    """Holm-Bonferroni adjusted p-values (monotone)."""
    order = sorted(pvalues, key=pvalues.get)
    m, running, out = len(order), 0.0, {}
    for i, key in enumerate(order):
        running = max(running, min(1.0, (m - i) * pvalues[key]))
        out[key] = running
    return out


def cohen_kappa(a: Sequence[int], b: Sequence[int], categories: Sequence[int], weights: str | None = None) -> float:
    """Cohen's kappa; weights=None (nominal) or 'quadratic' (ordinal)."""
    cats = list(categories)
    k = len(cats)
    index = {c: i for i, c in enumerate(cats)}
    observed = np.zeros((k, k))
    for x, y in zip(a, b):
        observed[index[x], index[y]] += 1
    n = observed.sum()
    if n == 0:
        return math.nan
    observed /= n
    expected = np.outer(observed.sum(axis=1), observed.sum(axis=0))
    i, j = np.meshgrid(range(k), range(k), indexing="ij")
    w = ((i - j) ** 2) / ((k - 1) ** 2) if weights == "quadratic" else (i != j).astype(float)
    denominator = (w * expected).sum()
    return float(1 - (w * observed).sum() / denominator) if denominator else math.nan


def auroc(scores: Sequence[float], labels: Sequence[int]) -> float:
    """Area under the ROC curve via the Mann-Whitney statistic (ties count one half)."""
    pos = [s for s, y in zip(scores, labels) if y]
    neg = [s for s, y in zip(scores, labels) if not y]
    if not pos or not neg:
        return math.nan
    order = sorted(scores)
    ranks: dict[float, float] = {}
    i = 0
    while i < len(order):
        j = i
        while j + 1 < len(order) and order[j + 1] == order[i]:
            j += 1
        ranks[order[i]] = (i + j) / 2 + 1
        i = j + 1
    rank_sum = sum(ranks[s] for s in pos)
    return (rank_sum - len(pos) * (len(pos) + 1) / 2) / (len(pos) * len(neg))


def spearman(x: Sequence[float], y: Sequence[float]) -> float:
    from scipy.stats import spearmanr

    if len(set(x)) < 2 or len(set(y)) < 2:
        return math.nan
    return float(spearmanr(x, y).statistic)


def ndcg(gains: Sequence[int], ideal_pool: Sequence[int], k: int) -> float:
    """nDCG@k with graded gains (2^g - 1); the ideal ranking uses all judged passages for the question."""
    def dcg(values):
        return sum((2 ** g - 1) / math.log2(r + 1) for r, g in enumerate(values[:k], 1))
    ideal = dcg(sorted(ideal_pool, reverse=True))
    return dcg(list(gains)) / ideal if ideal > 0 else 0.0


def krippendorff_alpha(units: Sequence[Sequence[float]], level: str = "interval") -> float:
    """Krippendorff's alpha for any number of raters per unit (Krippendorff 2011, "Computing
    Krippendorff's Alpha-Reliability"). ``units`` holds, for each unit, the values it received;
    units with fewer than two values are not pairable and are ignored. ``level`` is "nominal",
    "ordinal" or "interval"."""
    units = [list(u) for u in units if len(u) >= 2]
    values = sorted({v for u in units for v in u})
    index = {v: i for i, v in enumerate(values)}
    o = np.zeros((len(values), len(values)))  # coincidence matrix
    for u in units:
        m = len(u)
        for i, a in enumerate(u):
            for j, b in enumerate(u):
                if i != j:
                    o[index[a], index[b]] += 1 / (m - 1)
    n_c = o.sum(axis=1)
    n = n_c.sum()
    if n <= 1:
        return float("nan")

    def delta(c: int, k: int) -> float:
        if level == "nominal":
            return float(c != k)
        if level == "interval":
            return float((values[c] - values[k]) ** 2)
        if level == "ordinal":
            lo, hi = min(c, k), max(c, k)
            return float((n_c[lo:hi + 1].sum() - (n_c[lo] + n_c[hi]) / 2) ** 2)
        raise ValueError(level)

    r = range(len(values))
    observed = sum(o[c, k] * delta(c, k) for c in r for k in r)
    expected = sum(n_c[c] * n_c[k] * delta(c, k) for c in r for k in r) / (n - 1)
    return float(1 - observed / expected) if expected else float("nan")


def _auroc_fast(scores: np.ndarray, labels: np.ndarray) -> float:
    from scipy.stats import rankdata

    n_pos = int(labels.sum())
    n_neg = len(labels) - n_pos
    if n_pos == 0 or n_neg == 0:
        return math.nan
    ranks = rankdata(scores)  # average ranks for ties, as in auroc()
    return float((ranks[labels].sum() - n_pos * (n_pos + 1) / 2) / (n_pos * n_neg))


def cluster_bootstrap_auroc(scores: Sequence[float], labels: Sequence[int], clusters: Sequence,
                            resamples: int, seed: int, level: float = 0.95) -> tuple[float, float, float]:
    """AUROC with a percentile interval from resampling whole clusters (e.g. all answers to one
    question), since answers to the same question are not independent."""
    scores, labels = np.asarray(scores, dtype=float), np.asarray(labels, dtype=bool)
    ids = sorted(set(clusters))
    members = {c: [] for c in ids}
    for i, c in enumerate(clusters):
        members[c].append(i)
    members = [np.array(members[c]) for c in ids]
    rng = np.random.default_rng(seed)
    point = _auroc_fast(scores, labels)
    draws = []
    for _ in range(resamples):
        idx = np.concatenate([members[j] for j in rng.integers(0, len(ids), len(ids))])
        value = _auroc_fast(scores[idx], labels[idx])
        if not math.isnan(value):
            draws.append(value)
    alpha = (1 - level) / 2
    return point, float(np.quantile(draws, alpha)), float(np.quantile(draws, 1 - alpha))
