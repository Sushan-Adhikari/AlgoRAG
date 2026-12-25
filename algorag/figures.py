"""Figures for the paper, drawn from experiments/analysis/results.json only (never from raw data), so a
figure cannot disagree with the tables. Sizes match the LaTeX layout: one column is 3.30 in, the full
text width 6.85 in.

Colour follows the entity in every figure (palette validated for colour-vision deficiency; every
multi-series figure also varies the marker shape and carries a legend, so identity is never colour alone):
generators DeepSeek blue, Mistral orange, Gemma aqua; judges gpt-5-mini ink, DeepSeek blue, Claude red.
"""
from __future__ import annotations

import math
from pathlib import Path

from .analysis_names import CONDITION_NAMES, GENERATOR_NAMES, JUDGE_NAMES, RETRIEVER_NAMES, TOPIC_NAMES

COLUMN, TEXT = 3.30, 6.85  # LaTeX: \columnwidth 239.0 pt = 3.32 in, \textwidth 495.1 pt = 6.88 in
INK, MUTED, GRID = "#191919", "#666666", "#e6e6e6"
GENERATOR_STYLE = {"deepseek": ("#257de0", "o"), "mistral": ("#f47230", "s"), "gemma": ("#00b894", "^")}
JUDGE_STYLE = {"openai": (INK, "o"), "deepseek": ("#257de0", "s"), "haiku": ("#ec4647", "D")}
GENERATOR_ORDER = ["deepseek", "mistral", "gemma"]  # by size, largest first
CONTROLS = {"closed_book", "closed_book_few_shot", "random_context"}
MIN_TOPIC_N = 10  # topics with fewer questions are shown in grey, without colour
README_FIGURES = ("fig_retrieval", "fig_retrieval_effect", "fig_validity")  # also saved as PNG for the README
_PNG_DIR: list[Path] = []  # set by draw_all while it runs
BLUES = ["#cce3fd", "#9dc8f7", "#6aabf1", "#338ced", "#2370cd", "#1757ac", "#0e3d7e"]  # sequential ramp


def _style():
    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    plt.rcParams.update({
        "font.family": "serif", "font.serif": ["STIX Two Text", "STIXGeneral", "Times New Roman", "DejaVu Serif"],
        "mathtext.fontset": "stix", "font.size": 7.5, "axes.titlesize": 7.5, "axes.labelsize": 7.5,
        "xtick.labelsize": 7, "ytick.labelsize": 7, "legend.fontsize": 7, "axes.linewidth": 0.6,
        "axes.edgecolor": MUTED, "axes.labelcolor": INK, "xtick.color": MUTED, "ytick.color": MUTED,
        "xtick.labelcolor": INK, "ytick.labelcolor": INK, "xtick.major.width": 0.6, "ytick.major.width": 0.6,
        "xtick.major.size": 2.5, "ytick.major.size": 0, "axes.spines.top": False, "axes.spines.right": False,
        "axes.spines.left": False, "axes.grid": True, "axes.grid.axis": "x", "grid.color": GRID,
        "grid.linewidth": 0.6, "axes.axisbelow": True, "legend.frameon": False, "pdf.fonttype": 42,
        "savefig.bbox": "tight", "savefig.pad_inches": 0.02, "lines.solid_capstyle": "round",
        "figure.constrained_layout.use": True, "figure.constrained_layout.w_pad": 0.02,
        "figure.constrained_layout.h_pad": 0.02,
    })
    return plt


def _save(fig, path: Path) -> None:
    """Save so that the PDF, tight bounding box included, is exactly as wide as the figure was drawn
    (3.30 in for a column): tick labels and legends outside the axes otherwise make it wider and LaTeX
    would have to scale it, changing the font size."""
    import matplotlib.pyplot as plt

    target = fig.get_figwidth()
    pad = plt.rcParams["savefig.pad_inches"]
    for _ in range(4):
        fig.canvas.draw()
        width = fig.get_tightbbox().width + 2 * pad
        if abs(width - target) < 0.005:
            break
        fig.set_figwidth(fig.get_figwidth() - (width - target))
    fig.savefig(path, metadata={"CreationDate": None})  # no timestamp: re-running gives identical bytes
    if _PNG_DIR and path.stem in README_FIGURES:
        fig.savefig(_PNG_DIR[0] / f"{path.stem}.png", dpi=220, facecolor="white", metadata={"Software": None})
    plt.close(fig)


def _dot(ax, y, triple, color, marker, size=4.2, hollow=False, lw=1.1):
    point, lo, hi = triple
    ax.plot([lo, hi], [y, y], color=color, lw=lw, zorder=2)
    ax.plot([point], [y], marker=marker, ms=size, color=color, mfc="white" if hollow else color,
            mec=color, mew=1.0, zorder=3, ls="none")


def _rows(ax, labels):
    ax.set_yticks(range(len(labels)))
    ax.set_yticklabels(labels)
    ax.set_ylim(len(labels) - 0.5, -0.5)


def _legend(ax, handles, **kw):
    ax.legend(handles=handles, loc=kw.pop("loc", "lower center"), bbox_to_anchor=kw.pop("anchor", (0.5, 1.0)),
              ncol=kw.pop("ncol", len(handles)), handletextpad=0.3, columnspacing=1.0, borderaxespad=0.2, **kw)


def _handle(color, marker, label, hollow=False):
    from matplotlib.lines import Line2D
    return Line2D([], [], color=color, marker=marker, ms=4.2, lw=1.1, mfc="white" if hollow else color,
                  mec=color, label=label)


# ---------------------------------------------------------------------------------------------
def retrieval(results: dict, path: Path) -> bool:
    """nDCG@4 per retriever under each judge that graded every pool."""
    if "retrieval" not in results:
        return False
    plt = _style()
    blocks = {"openai": results["retrieval"]}
    blocks.update({j: b for j, b in results.get("retrieval_robustness", {}).items() if j in JUDGE_STYLE})
    primary = results["retrieval"]["by_retriever"]
    order = sorted(primary, key=lambda r: -primary[r]["ndcg_at_k"][0])
    fig, ax = plt.subplots(figsize=(COLUMN, 0.2 * len(order) + 0.55))
    offsets = {j: (i - (len(blocks) - 1) / 2) * 0.22 for i, j in enumerate(blocks)}
    for j, block in blocks.items():
        color, marker = JUDGE_STYLE[j]
        for i, r in enumerate(order):
            _dot(ax, i + offsets[j], block["by_retriever"][r]["ndcg_at_k"], color, marker, size=3.6)
    _rows(ax, [RETRIEVER_NAMES[r] for r in order])
    ax.set_xlabel("nDCG@4 (95% bootstrap CI)")
    ax.set_xlim(-0.03, 1)
    _legend(ax, [_handle(*JUDGE_STYLE[j], JUDGE_NAMES[j]) for j in blocks], fontsize=6.5)
    _save(fig, path)
    plt.close(fig)
    return True


def ablation(results: dict, path: Path) -> bool:
    """Paired nDCG@4 differences for each component, under each judge."""
    if "retrieval" not in results:
        return False
    plt = _style()
    blocks = {"openai": results["retrieval"]}
    blocks.update({j: b for j, b in results.get("retrieval_robustness", {}).items() if j in JUDGE_STYLE})
    keys = list(results["retrieval"]["ndcg_contrasts"])
    label = {k: " vs ".join(RETRIEVER_NAMES[x].replace(" (full)", "").replace(" (RRF)", "")
                            for x in k.split(" - ")) for k in keys}
    fig, ax = plt.subplots(figsize=(COLUMN, 0.24 * len(keys) + 0.55))
    offsets = {j: (i - (len(blocks) - 1) / 2) * 0.24 for i, j in enumerate(blocks)}
    for j, block in blocks.items():
        color, marker = JUDGE_STYLE[j]
        for i, k in enumerate(keys):
            _dot(ax, i + offsets[j], block["ndcg_contrasts"][k], color, marker, size=3.6)
    ax.axvline(0, color=MUTED, lw=0.7, zorder=1)
    _rows(ax, [label[k] for k in keys])
    ax.set_xlabel(r"$\Delta$ nDCG@4, first minus second (95% CI)")
    _legend(ax, [_handle(*JUDGE_STYLE[j], JUDGE_NAMES[j]) for j in blocks], fontsize=6.5)
    _save(fig, path)
    plt.close(fig)
    return True


def correctness(results: dict, path: Path) -> bool:
    """Fully-correct rate per condition, one panel per generator."""
    gens = [g for g in GENERATOR_ORDER if g in results.get("generation", {})]
    if not gens:
        return False
    plt = _style()
    conds = [c for c in CONDITION_NAMES if any(c in results["generation"][g]["conditions"] for g in gens)]
    lows = [100 * results["generation"][g]["conditions"][c]["correct"][1]
            for g in gens for c in results["generation"][g]["conditions"]]
    low = max(0, 10 * math.floor(min(lows) / 10) - 10)  # same scale in every panel
    fig, axes = plt.subplots(1, len(gens), figsize=(TEXT, 0.19 * len(conds) + 0.6), sharey=True, squeeze=False)
    for ax, g in zip(axes[0], gens):
        block = results["generation"][g]["conditions"]
        color, marker = GENERATOR_STYLE[g]
        if "closed_book" in block:
            ax.axvline(100 * block["closed_book"]["correct"][0], color=MUTED, lw=0.7, ls=(0, (2, 2)), zorder=1)
        for i, c in enumerate(conds):
            if c in block:
                _dot(ax, i, [100 * x for x in block[c]["correct"]], color, marker, hollow=c in CONTROLS)
        ax.set_title(f"{GENERATOR_NAMES[g]}; n = {results['generation'][g]['n_questions']}", loc="left", color=INK)
        ax.set_xlim(low, 100)
        ax.set_xlabel("Judged fully correct (%)")
    _rows(axes[0][0], [CONDITION_NAMES[c] for c in conds])
    _save(fig, path)
    plt.close(fig)
    return True


def retrieval_effect(results: dict, path: Path) -> bool:
    """Each condition minus closed book, paired over questions, all generators in one panel."""
    gens = [g for g in GENERATOR_ORDER if g in results.get("generation", {})]
    if not gens:
        return False
    plt = _style()
    conds = [c for c in CONDITION_NAMES if c != "closed_book"
             and any("vs_closed_book" in results["generation"][g]["conditions"].get(c, {}) for g in gens)]
    fig, ax = plt.subplots(figsize=(COLUMN, 0.27 * len(conds) + 0.6))
    offsets = {g: (i - (len(gens) - 1) / 2) * 0.25 for i, g in enumerate(gens)}
    for g in gens:
        color, marker = GENERATOR_STYLE[g]
        for i, c in enumerate(conds):
            cell = results["generation"][g]["conditions"].get(c, {})
            if "vs_closed_book" in cell:
                _dot(ax, i + offsets[g], [100 * x for x in cell["vs_closed_book"]], color, marker, size=3.6,
                     hollow=c in CONTROLS)
    ax.axvline(0, color=MUTED, lw=0.7, zorder=1)
    _rows(ax, [CONDITION_NAMES[c] for c in conds])
    ax.set_xlabel("Change in fully-correct rate vs closed book (points, 95% CI)")
    _legend(ax, [_handle(*GENERATOR_STYLE[g], GENERATOR_NAMES[g].split(" (")[0]) for g in gens], fontsize=6.5)
    _save(fig, path)
    plt.close(fig)
    return True


def robustness(results: dict, path: Path) -> bool:
    """The four pre-specified contrasts of each generator under every judge that graded it."""
    gens = [g for g in GENERATOR_ORDER if g in results.get("generation", {})]
    if not gens:
        return False
    plt = _style()
    judges = [j for j in JUDGE_STYLE if j == "openai" or j in results.get("judge_robustness", {})]
    fig, axes = plt.subplots(1, len(gens), figsize=(TEXT, 1.8), sharey=True, squeeze=False)
    keys = [k for k, c in results["generation"][gens[0]]["contrasts"].items() if c.get("primary")]
    offsets = {j: (i - (len(judges) - 1) / 2) * 0.22 for i, j in enumerate(judges)}
    shown = set()
    for ax, g in zip(axes[0], gens):
        for j in judges:
            block = (results["generation"][g] if j == "openai"
                     else results["judge_robustness"].get(j, {}).get(g))
            if not block:
                continue
            shown.add(j)
            for i, k in enumerate(keys):
                if k in block["contrasts"]:
                    _dot(ax, i + offsets[j], [100 * x for x in block["contrasts"][k]["diff_correct"]],
                         *JUDGE_STYLE[j], size=3.4)
        ax.axvline(0, color=MUTED, lw=0.7, zorder=1)
        ax.set_title(GENERATOR_NAMES[g], loc="left", color=INK)
        ax.set_xlabel("Difference (points, 95% CI)")
    labels = []
    for k in keys:
        a, b = k.split(" vs ")
        labels.append(f"{CONDITION_NAMES[a]} \u2212 {CONDITION_NAMES[b].lower()}")
    _rows(axes[0][0], labels)
    fig.legend(handles=[_handle(*JUDGE_STYLE[j], f"judged by {JUDGE_NAMES[j]}") for j in judges if j in shown],
               loc="outside upper center", ncol=len(shown), handletextpad=0.5, columnspacing=2.2, fontsize=6.5)
    _save(fig, path)
    return True


def validity(results: dict, path: Path) -> bool:
    """AUROC of each automatic score for separating judged-correct answers from the rest."""
    mv = results.get("metric_validity")
    if not mv:
        return False
    from .report import METRIC_LABELS

    plt = _style()
    keys = [k for k in METRIC_LABELS if k in mv["by_metric"] and "auroc_ci" in mv["by_metric"][k]]
    keys.sort(key=lambda k: mv["by_metric"][k]["auroc_correct"])
    fig, ax = plt.subplots(figsize=(COLUMN, 0.2 * len(keys) + 0.45))
    for i, k in enumerate(keys):
        judged = k == "rubric6"
        _dot(ax, i, mv["by_metric"][k]["auroc_ci"], INK if judged else "#257de0", "o", hollow=judged)
    ax.axvline(0.5, color=MUTED, lw=0.7, ls=(0, (2, 2)), zorder=1)
    _rows(ax, [METRIC_LABELS[k] for k in keys])
    ax.text(0.51, len(keys) - 0.6, "chance", ha="left", va="bottom", fontsize=6.5, color=MUTED)
    ax.set_xlim(0.2, 1.0)
    ax.set_xlabel("AUROC for a fully correct answer (95% CI)")
    _save(fig, path)
    plt.close(fig)
    return True


def topics(results: dict, path: Path) -> bool:
    """Closed-book correct rate by topic and generator, and the change under AlgoRAG."""
    gens = [g for g in GENERATOR_ORDER if g in results.get("generation", {})]
    if not gens:
        return False
    import numpy as np
    from matplotlib.colors import LinearSegmentedColormap, TwoSlopeNorm

    plt = _style()
    plt.rcParams.update({"axes.grid": False})
    topic_keys = [t for t in TOPIC_NAMES if any(t in results["generation"][g]["conditions"]["closed_book"]["by_topic"]
                                               for g in gens)]
    base = np.array([[100 * results["generation"][g]["conditions"]["closed_book"]["by_topic"].get(t, math.nan)
                      for g in gens] for t in topic_keys])
    delta = np.array([[100 * (results["generation"][g]["conditions"].get("algorag", {}).get("by_topic", {}).get(t, math.nan)
                              - results["generation"][g]["conditions"]["closed_book"]["by_topic"].get(t, math.nan))
                       for g in gens] for t in topic_keys])
    fig, axes = plt.subplots(1, 2, figsize=(0.62 * TEXT, 0.21 * len(topic_keys) + 0.85), sharey=True)
    seq = LinearSegmentedColormap.from_list("seq", ["#ffffff"] + BLUES)
    div = LinearSegmentedColormap.from_list("div", ["#ec4647", "#efefef", "#257de0"])
    span = max(10.0, float(np.nanmax(np.abs(delta))))
    counts = results["dataset"]["by_topic"]
    small = np.array([[counts.get(t, 0) < MIN_TOPIC_N] * len(gens) for t in topic_keys])
    for ax, data, cmap, norm in ((axes[0], base, seq, None), (axes[1], delta, div, TwoSlopeNorm(0, -span, span))):
        shown = np.where(small, np.nan, data)  # too few questions to colour: number only, in grey
        ax.imshow(shown, cmap=cmap, norm=norm, vmin=None if norm else 0, vmax=None if norm else 100, aspect="auto")
        for (i, j), v in np.ndenumerate(data):
            if not math.isnan(v):
                light = not small[i, j] and ((norm is None and v > 60) or (norm is not None and abs(v) > 0.6 * span))
                text = f"{v:.0f}" if norm is None or round(v) == 0 else f"{v:+.0f}"
                ax.text(j, i, text.replace("-", "\u2212"), ha="center", va="center", fontsize=6.5,
                        color="white" if light else (MUTED if small[i, j] else INK))
        ax.set_xticks(range(len(gens)))
        ax.set_xticklabels([GENERATOR_NAMES[g].split(" ")[0].split("-")[0] for g in gens])
        ax.tick_params(length=0)
        for side in ("top", "right", "left", "bottom"):
            ax.spines[side].set_visible(False)
    axes[0].set_yticks(range(len(topic_keys)))
    axes[0].set_yticklabels([f"{TOPIC_NAMES[t]} ({counts.get(t, 0)})" for t in topic_keys])
    axes[0].set_title("Closed book\n(% fully correct)", color=INK)
    axes[1].set_title("AlgoRAG \u2212 closed book\n(points)", color=INK)
    _save(fig, path)
    plt.close(fig)
    return True


def judge_confusion(results: dict, path: Path) -> bool:
    """Primary judge's grade against each other judge's grade on the same answers."""
    pairs = {j: a for j, a in results.get("judge_agreement", {}).items() if a.get("confusion") and j in JUDGE_STYLE}
    if not pairs:
        return False
    import numpy as np
    from matplotlib.colors import LinearSegmentedColormap

    plt = _style()
    plt.rcParams.update({"axes.grid": False})
    fig, axes = plt.subplots(1, len(pairs), figsize=(COLUMN if len(pairs) <= 2 else TEXT, 1.85), squeeze=False)
    cmap = LinearSegmentedColormap.from_list("seq", ["#ffffff"] + BLUES)
    for ax, (j, a) in zip(axes[0], pairs.items()):
        m = np.zeros((3, 3))
        for cell, count in a["confusion"].items():
            x, y = (int(v) for v in cell.split("->"))
            m[x, y] = count
        share = m / m.sum()
        ax.imshow(share, cmap=cmap, vmin=0, vmax=max(0.5, share.max()))
        for (r, c), v in np.ndenumerate(m):
            ax.text(c, r, f"{int(v)}", ha="center", va="center", fontsize=6.5,
                    color="white" if share[r, c] > 0.3 else INK)
        ax.set_xticks(range(3))
        ax.set_yticks(range(3))
        ax.set_xticklabels(["0", "1", "2"])
        ax.set_yticklabels(["0", "1", "2"])
        ax.set_xlabel(JUDGE_NAMES[j])
        if ax is axes[0][0]:
            ax.set_ylabel(JUDGE_NAMES["openai"])
        ax.set_title(rf"$\kappa_q$ = {a['kappa_quadratic']:.2f}, n = {a['n']}", loc="left", color=INK, fontsize=7)
        ax.tick_params(length=0)
        for side in ("top", "right", "left", "bottom"):
            ax.spines[side].set_visible(False)
    _save(fig, path)
    plt.close(fig)
    return True


FIGURES = {"fig_retrieval": retrieval, "fig_ablation": ablation, "fig_correctness": correctness,
           "fig_retrieval_effect": retrieval_effect, "fig_robustness": robustness, "fig_validity": validity, "fig_topics": topics,
           "fig_judges": judge_confusion}


def draw_all(results: dict, out: Path, png_dir: Path | None = None) -> list[str]:
    """Draw every figure as a PDF in `out`; with `png_dir`, also write the README figures there as PNG."""
    if png_dir is not None:
        png_dir.mkdir(parents=True, exist_ok=True)
        _PNG_DIR.append(png_dir)
    try:
        return [name for name, draw in FIGURES.items() if draw(results, out / f"{name}.pdf")]
    finally:
        _PNG_DIR.clear()
