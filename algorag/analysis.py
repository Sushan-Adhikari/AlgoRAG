"""Turn archived generations and judgments into every number, table and figure in the paper.

    python -m algorag.analysis            # writes experiments/analysis/results.json and paper/generated/*

The analysis reads only committed JSONL files, so it is exactly reproducible offline.
"""

from __future__ import annotations

import json
import math
import re
import sys
from collections import Counter, defaultdict
from pathlib import Path

import numpy as np

from . import stats
from .prompts import RUBRIC_CRITERIA
from .analysis_names import CONDITION_NAMES, RETRIEVER_NAMES, TOPIC_NAMES  # noqa: F401
from .pipeline import EXP, ROOT, TOPICS, config, load_chunks, read_jsonl, sha256_path, write_json

OUT_TEX = ROOT / "paper" / "generated"
JSON_BLOCK = re.compile(r"\{.*\}", re.S)


def parse_json(text: str):
    text = text.strip()
    if text.startswith("```"):
        text = text.strip("`").split("\n", 1)[1] if "\n" in text else text
    match = JSON_BLOCK.search(text)
    if not match:
        raise ValueError("no JSON object")
    return json.loads(match.group(0))


# ---------------------------------------------------------------------------------------------
def load_answer_judgments(judge: str) -> tuple[dict, dict, Counter]:
    """-> {(generator, qid, condition): grade}, {(generator, qid): reference_appears_wrong}, problems."""
    from .pipeline import current_answer_judgments

    grades, ref_flags, problems = {}, {}, Counter()
    if not (EXP / "judgments" / f"answers.{judge}.jsonl").exists():
        return grades, ref_flags, problems
    for (generator, qid), record in current_answer_judgments(judge).items():
        try:
            parsed = parse_json(record["response_text"])
            by_label = {str(g["id"]).strip(): g for g in parsed["grades"]}
            labels = record["meta"]["labels"]
            if set(by_label) != set(labels):
                raise ValueError("label set mismatch")
            for label, info in labels.items():
                score = int(by_label[label]["score"])
                if score not in (0, 1, 2):
                    raise ValueError("score out of range")
                rubric = by_label[label].get("rubric") or {}
                rubric_values = [int(rubric[c]) for c in RUBRIC_CRITERIA if c in rubric]
                grades[(generator, qid, info["condition"])] = {
                    "score": score, "error_types": list(by_label[label].get("error_types") or []),
                    "rubric": {c: int(rubric[c]) for c in RUBRIC_CRITERIA if c in rubric},
                    "rubric_mean": (sum(rubric_values) / len(RUBRIC_CRITERIA)
                                    if len(rubric_values) == len(RUBRIC_CRITERIA) else None),
                    "rationale": by_label[label].get("rationale", ""), "generation_key": info["generation_key"],
                    "position": sorted(labels).index(label), "batch_size": len(labels),
                }
            ref_flags[(generator, qid)] = bool(parsed.get("reference_appears_wrong"))
        except (ValueError, KeyError, TypeError, json.JSONDecodeError) as exc:
            problems[f"unparseable: {type(exc).__name__}"] += 1
    return grades, ref_flags, problems


def load_passage_judgments(judge: str) -> tuple[dict, Counter]:
    from .pipeline import current_passage_judgments

    scores, problems = {}, Counter()
    if not (EXP / "judgments" / f"passages.{judge}.jsonl").exists():
        return scores, problems
    for record in current_passage_judgments(judge).values():
        try:
            parsed = parse_json(record["response_text"])
            for label, chunk_id in record["meta"]["labels"].items():
                value = int(parsed[label])
                if value not in (0, 1, 2):
                    raise ValueError("score out of range")
                scores[(record["meta"]["question_id"], chunk_id)] = value
        except (ValueError, KeyError, TypeError, json.JSONDecodeError) as exc:
            problems[f"unparseable: {type(exc).__name__}"] += 1
    return scores, problems


def load_generations(generator: str) -> dict:
    from .pipeline import current_generations

    if not (EXP / "generations" / f"{generator}.jsonl").exists():
        return {}
    return current_generations(generator)


# ---------------------------------------------------------------------------------------------
def retrieval_analysis(questions, retrieval, passage_scores, k, cfg_analysis) -> dict:
    out = {}
    judged_q = [q for q in questions if all(
        (q["question_id"], h["chunk_id"]) in passage_scores
        for name in RETRIEVER_NAMES for h in retrieval[q["question_id"]][name])]
    pools = {q["question_id"]: [s for (qid, _), s in passage_scores.items() if qid == q["question_id"]] for q in judged_q}
    per_question = defaultdict(dict)
    for name in RETRIEVER_NAMES:
        p_at_k, hit, ndcg = [], [], []
        for q in judged_q:
            gains = [passage_scores[(q["question_id"], h["chunk_id"])] for h in retrieval[q["question_id"]][name]]
            p_at_k.append(sum(g == 2 for g in gains) / k)
            hit.append(1.0 if any(g == 2 for g in gains) else 0.0)
            ndcg.append(stats.ndcg(gains, pools[q["question_id"]], k))
            per_question[name][q["question_id"]] = ndcg[-1]
        B, seed = cfg_analysis["bootstrap_resamples"], cfg_analysis["bootstrap_seed"]
        out[name] = {"n_questions": len(judged_q), "precision_at_k": stats.bootstrap_ci(p_at_k, B, seed),
                     "success_at_k": stats.bootstrap_ci(hit, B, seed), "ndcg_at_k": stats.bootstrap_ci(ndcg, B, seed)}
    contrasts = {}
    for a, b in [("bm25_math", "bm25"), ("dense_math", "dense"), ("hybrid", "dense"), ("hybrid", "bm25"),
                 ("hybrid_math", "hybrid"), ("algorag", "hybrid_math"), ("algorag", "dense")]:
        ids = sorted(per_question[a])
        contrasts[f"{a} - {b}"] = stats.paired_bootstrap_diff(
            [per_question[a][i] for i in ids], [per_question[b][i] for i in ids],
            cfg_analysis["bootstrap_resamples"], cfg_analysis["bootstrap_seed"])
    return {"by_retriever": out, "ndcg_contrasts": contrasts, "n_judged_questions": len(judged_q)}


def generation_analysis(questions, generator, grades, generations, conditions, cfg_analysis) -> dict:
    B, seed = cfg_analysis["bootstrap_resamples"], cfg_analysis["bootstrap_seed"]
    qids = [q["question_id"] for q in questions if all((generator, q["question_id"], c) in grades for c in conditions)]
    topic_of = {q["question_id"]: q["topic"] for q in questions}
    table = {}
    for c in conditions:
        scores = [grades[(generator, qid, c)]["score"] for qid in qids]
        records = [generations[(qid, c)] for qid in qids]
        out_tokens = [((r.get("usage") or {}).get("completion_tokens") or 0) for r in records]
        table[c] = {
            "n": len(qids),
            "correct": stats.bootstrap_ci([s == 2 for s in scores], B, seed),
            "at_least_partial": stats.bootstrap_ci([s >= 1 for s in scores], B, seed),
            "mean_score": stats.bootstrap_ci(scores, B, seed),
            "rubric_mean": stats.bootstrap_ci(
                [grades[(generator, qid, c)]["rubric_mean"] for qid in qids
                 if grades[(generator, qid, c)]["rubric_mean"] is not None], B, seed),
            "rubric_criteria": {crit: float(np.mean([grades[(generator, qid, c)]["rubric"].get(crit, 0) for qid in qids]))
                                for crit in RUBRIC_CRITERIA} if qids else {},
            "truncated": sum(r["finish_reason"] == "length" for r in records),
            "median_output_tokens": float(np.median(out_tokens)) if out_tokens else math.nan,
            "median_latency_s": float(np.median([r["latency_seconds"] for r in records])) if records else math.nan,
            "by_topic": {t: float(np.mean([grades[(generator, q, c)]["score"] == 2 for q in qids if topic_of[q] == t]))
                         for t in TOPICS if any(topic_of[q] == t for q in qids)},
            "error_types": dict(Counter(e for qid in qids for e in grades[(generator, qid, c)]["error_types"])),
        }
    # Descriptive: every condition against closed book (for the figure); tests use the contrasts below.
    if "closed_book" in conditions:
        base = [grades[(generator, q, "closed_book")]["score"] == 2 for q in qids]
        for c in conditions:
            if c != "closed_book":
                table[c]["vs_closed_book"] = stats.paired_bootstrap_diff(
                    [grades[(generator, q, c)]["score"] == 2 for q in qids], base, B, seed)
    contrasts, pvalues = {}, {}
    for a, b in cfg_analysis["primary_contrasts"] + cfg_analysis.get("secondary_contrasts", []):
        if a not in conditions or b not in conditions:
            continue
        ca = [grades[(generator, q, a)]["score"] == 2 for q in qids]
        cb = [grades[(generator, q, b)]["score"] == 2 for q in qids]
        a_only, b_only, p = stats.mcnemar_exact(ca, cb)
        key = f"{a} vs {b}"
        contrasts[key] = {"diff_correct": stats.paired_bootstrap_diff(ca, cb, B, seed), "a_only": a_only,
                          "b_only": b_only, "p_mcnemar": p,
                          "primary": [a, b] in cfg_analysis["primary_contrasts"]}
        if contrasts[key]["primary"]:
            pvalues[key] = p
    for key, adjusted in stats.holm(pvalues).items():
        contrasts[key]["p_holm"] = adjusted
    return {"n_questions": len(qids), "conditions": table, "contrasts": contrasts}


METRICS = ("bleu4", "chrf", "rouge_1", "rouge_2", "rouge_l", "embedding_cosine", "v1_heuristic", "rubric6", "words")


def metric_validity(questions, generators, grades, generations_by_gen, resamples: int = 10000,
                    seed: int = 7) -> dict:
    """How well do reference-based scores, v1's heuristic and the six-criterion rubric track correctness?"""
    from evaluation.metrics import EvaluationMetrics  # v1's heuristic, used only because it is under audit

    from . import textmetrics

    heuristic = EvaluationMetrics()
    q_by_id = {q["question_id"]: q for q in questions}
    rows, pairs = [], []
    for (gen, qid, c), grade in sorted(grades.items()):
        if gen not in generators or (qid, c) not in generations_by_gen[gen]:
            continue
        answer, refs = generations_by_gen[gen][(qid, c)]["response_text"], q_by_id[qid]["references"]
        v1 = heuristic.compute_pedagogical_quality(answer, {"query_type": q_by_id[qid]["query_type"]})
        rows.append({"generator": gen, "question_id": qid, "correct": int(grade["score"] == 2), "score": grade["score"],
                     **textmetrics.lexical_scores(answer, refs),
                     "v1_heuristic": v1["overall_pedagogical_score"],
                     "rubric6": grade["rubric_mean"] if grade["rubric_mean"] is not None else math.nan,
                     "words": len(answer.split())})
        pairs.append((answer, refs))
    if pairs:
        def encode(texts):
            from .embed import Encoder
            e = config()["embedding"]
            return Encoder(e["model"], e["revision"], e["batch_size"])(texts)
        cosines = textmetrics.embedding_cosines(pairs, EXP / "analysis" / "answer_embeddings.npz", encode)
        for row, cos in zip(rows, cosines):
            row["embedding_cosine"] = cos
    out = {"n_answers": len(rows), "bleu_signature": textmetrics.bleu_signature(),
           "chrf_signature": textmetrics.chrf_signature(), "by_metric": {}}
    for metric in METRICS:
        kept = [r for r in rows if not (isinstance(r[metric], float) and math.isnan(r[metric]))]
        xs, ys = [r[metric] for r in kept], [r["correct"] for r in kept]
        out["by_metric"][metric] = {
            "n": len(kept), "auroc_correct": stats.auroc(xs, ys) if 0 < sum(ys) < len(ys) else math.nan,
            "auroc_ci": stats.cluster_bootstrap_auroc(xs, ys, [r["question_id"] for r in kept], resamples,
                                                      seed) if 0 < sum(ys) < len(ys) else [math.nan] * 3,
            "spearman_score": stats.spearman(xs, [r["score"] for r in kept]),
            "mean_correct": float(np.mean([x for x, y in zip(xs, ys) if y])) if any(ys) else math.nan,
            "mean_incorrect": float(np.mean([x for x, y in zip(xs, ys) if not y])) if not all(ys) else math.nan}
    return out


def human_validation(labels: list[dict], judge_grades: dict) -> dict:
    """Reliability of the human grades (Krippendorff's alpha) and how each judge compares with them.

    For each judge, alpha is recomputed with the judge added as one more rater: if the judge grades like
    a typical human rater, alpha stays about the same. Agreement on "fully correct" is measured against
    the human majority, on items where the majority is not tied."""
    by_item = defaultdict(list)
    for r in labels:
        by_item[r["item_id"]].append(r)
    multi = {i: rs for i, rs in by_item.items() if len(rs) >= 2}
    out = {"n_items": len(by_item), "n_multi_rated": len(multi), "n_raters": len({r["rater"] for r in labels}),
           "n_grades": len(labels), "human_mean_score": float(np.mean([r["score"] for r in labels])),
           "alpha_ordinal": stats.krippendorff_alpha([[r["score"] for r in rs] for rs in multi.values()], "ordinal"),
           "alpha_correct": stats.krippendorff_alpha([[r["score"] == 2 for r in rs] for rs in multi.values()],
                                                     "nominal"),
           "judges": {}}
    for judge, grades in judge_grades.items():
        units, units_bin, agree, n_majority, pairs = [], [], [], 0, []
        for rs in multi.values():
            key = (rs[0]["generator"], rs[0]["question_id"], rs[0]["condition"])
            if key not in grades:
                continue
            j = grades[key]["score"]
            units.append([r["score"] for r in rs] + [j])
            units_bin.append([r["score"] == 2 for r in rs] + [j == 2])
            votes = Counter(r["score"] == 2 for r in rs)
            if votes[True] != votes[False]:
                n_majority += 1
                agree.append((votes[True] > votes[False]) == (j == 2))
            pairs += [(r["score"], j) for r in rs]
        if not units:
            continue
        human_only = [u[:-1] for u in units]
        out["judges"][judge] = {
            "n_items": len(units),
            "alpha_humans_only": stats.krippendorff_alpha(human_only, "ordinal"),
            "alpha_with_judge": stats.krippendorff_alpha(units, "ordinal"),
            "alpha_correct_with_judge": stats.krippendorff_alpha(units_bin, "nominal"),
            "majority_agreement_correct": float(np.mean(agree)) if agree else float("nan"),
            "n_majority": n_majority,
            "kappa_quadratic_vs_each_rater": stats.cohen_kappa([a for a, _ in pairs], [b for _, b in pairs],
                                                               [0, 1, 2], "quadratic"),
            "judge_mean_score": float(np.mean([u[-1] for u in units])),
            "human_mean_score": float(np.mean([x for u in human_only for x in u]))}
    return out


MIN_ROBUSTNESS_QUESTIONS = 10  # below this a recomputed comparison is too noisy to report


def position_effect(grades: dict) -> dict:
    """Correct rate by the answer's slot in the judge prompt. Conditions are shuffled into slots at
    random, so without position bias every slot has the same expected rate."""
    out = {}
    for g in sorted({k[0] for k in grades}):
        by_pos = defaultdict(list)
        for (gen, _qid, _c), grade in grades.items():
            if gen == g:
                by_pos[grade["position"]].append(grade["score"] == 2)
        rates = {pos: float(np.mean(v)) for pos, v in sorted(by_pos.items())}
        positions = [p for p, v in sorted(by_pos.items()) for _ in v]
        values = [x for _, v in sorted(by_pos.items()) for x in v]
        table = [[sum(v), len(v) - sum(v)] for _, v in sorted(by_pos.items())]
        from scipy.stats import chi2_contingency
        chi2 = chi2_contingency(table, correction=False) if len(table) > 1 and min(map(sum, zip(*table))) > 0 else None
        out[g] = {"rate_by_position": rates, "n_by_position": {p: len(v) for p, v in sorted(by_pos.items())},
                  "spearman_position_correct": stats.spearman(positions, values),
                  "chi2_independence_p": float(chi2.pvalue) if chi2 is not None else None}
    return out


ABLATION_PAIRS = [("bm25", "bm25_math"), ("dense", "dense_math"), ("hybrid", "hybrid_math"), ("hybrid_math", "algorag"),
                  ("bm25", "dense"), ("dense", "hybrid")]


def ablation_sensitivity(retrieval: dict) -> dict:
    """How often does switching a component change the top-k passages a generator would see?"""
    out = {}
    for a, b in ABLATION_PAIRS:
        jacc, changed = [], 0
        for res in retrieval.values():
            sa = {h["chunk_id"] for h in res[a]}
            sb = {h["chunk_id"] for h in res[b]}
            jacc.append(len(sa & sb) / len(sa | sb))
            changed += sa != sb
        out[f"{a} -> {b}"] = {"questions_with_different_set": changed, "n": len(retrieval),
                              "mean_jaccard": float(np.mean(jacc))}
    return out


def retrieval_success_effect(questions, generation, grades, retrieval, passage_scores, cfg) -> dict:
    """Mechanism check: correct-rate change over closed book, split by whether the condition's own
    top-k contained a passage judged directly useful (score 2)."""
    out = {}
    conds_cfg = cfg["generation"]["conditions"]
    for g, block in generation.items():
        for c in block["conditions"]:
            retriever = conds_cfg[c]["retriever"]
            if not retriever or "closed_book" not in block["conditions"]:
                continue
            groups = {"useful_passage_retrieved": [], "no_useful_passage": []}
            for q in questions:
                qid = q["question_id"]
                if (g, qid, c) not in grades or (g, qid, "closed_book") not in grades:
                    continue
                hits = [passage_scores.get((qid, h["chunk_id"])) for h in retrieval[qid][retriever]]
                if any(v is None for v in hits):
                    continue
                key = "useful_passage_retrieved" if 2 in hits else "no_useful_passage"
                groups[key].append((grades[(g, qid, c)]["score"] == 2) - (grades[(g, qid, "closed_book")]["score"] == 2))
            B, seed = cfg["analysis"]["bootstrap_resamples"], cfg["analysis"]["bootstrap_seed"]
            out.setdefault(g, {})[c] = {k: {"n": len(v), "diff_correct": float(np.mean(v)) if v else math.nan,
                                           "ci": stats.bootstrap_ci(v, B, seed) if len(v) >= 2 else [math.nan] * 3}
                                       for k, v in groups.items()}
    return out


def context_use(questions, generation, grades, generations, retrieval, chunks, cfg, n: int = 5) -> dict:
    """How much of each answer is copied from the passages it was given: the share of the answer's word
    n-grams that occur verbatim in those passages. Closed-book answers are compared with the passages the
    dense retriever would have supplied, as a no-exposure baseline."""
    from .textmetrics import rouge_tokens

    def grams(text):
        toks = rouge_tokens(text)
        return {tuple(toks[i:i + n]) for i in range(len(toks) - n + 1)}

    chunk_grams = {}
    conds_cfg = cfg["generation"]["conditions"]
    out = {}
    for g, block in generation.items():
        for c in block["conditions"]:
            retriever = conds_cfg[c]["retriever"] or ("dense" if c == "closed_book" else None)
            if not retriever:
                continue
            shares, correct = [], []
            for q in questions:
                qid = q["question_id"]
                if (g, qid, c) not in grades or (qid, c) not in generations[g]:
                    continue
                answer = grams(generations[g][(qid, c)]["response_text"])
                if not answer:
                    continue
                passage = set()
                for hit in retrieval[qid][retriever]:
                    if hit["chunk_id"] not in chunk_grams:
                        chunk_grams[hit["chunk_id"]] = grams(chunks[hit["chunk_id"]])
                    passage |= chunk_grams[hit["chunk_id"]]
                shares.append(len(answer & passage) / len(answer))
                correct.append(grades[(g, qid, c)]["score"] == 2)
            if shares:
                shares, correct = np.array(shares), np.array(correct)
                out.setdefault(g, {})[c] = {
                    "n": len(shares), "mean_share": float(shares.mean()),
                    "mean_share_correct": float(shares[correct].mean()) if correct.any() else math.nan,
                    "mean_share_not_correct": float(shares[~correct].mean()) if (~correct).any() else math.nan,
                    "max_share": float(shares.max()), "baseline": c == "closed_book"}
    return {"ngram": n, "by_generator": out}


# An answer that refers to the passages ("the provided text", "[3]") can reveal its condition to the judge.
# Array indexing such as DP[1] or m[1][2] is excluded; "in the context of" is not a reference.
PASSAGE_REFERENCE = re.compile(
    r"(?<![\w\]\)\}$\\])\[\s*[1-4]\s*\](?!\s*[=\[\]])|\bpassages?\b|"
    r"\bprovided (?:text|context|information|material|excerpts?|sources?|passages?|references?)\b|"
    r"\b(?:given|supplied) (?:text|context|passages?|excerpts?)\b|\bexcerpts?\b|"
    r"\b(?:suggested by|according to|from|in) the (?:context|text)\b(?! of)", re.IGNORECASE)


def blinding_check(questions, generation, grades, generations, cfg) -> dict:
    """How often answers refer to the passages, and whether the comparisons hold without those questions."""
    out = {}
    for g, block in generation.items():
        conds = list(block["conditions"])
        flagged = {c: sorted(qid for (qid, cond), r in generations[g].items()
                             if cond == c and PASSAGE_REFERENCE.search(r["response_text"])) for c in conds}
        dropped = {qid for qids in flagged.values() for qid in qids}
        kept = {k: v for k, v in grades.items() if k[0] != g or k[1] not in dropped}
        result = {"n_referring": {c: len(v) for c, v in flagged.items()}, "n_questions_dropped": len(dropped)}
        if len(dropped) < block["n_questions"] - MIN_ROBUSTNESS_QUESTIONS:
            result["without_referring_questions"] = generation_analysis(
                questions, g, kept, generations[g], conds, cfg["analysis"])
        out[g] = result
    return out


def context_fit(generations: dict, cfg: dict) -> dict:
    """For locally run models: did every prompt fit the context window with room for the output?"""
    out = {}
    max_out = cfg["generation"]["max_output_tokens"]
    for g, records in generations.items():
        spec = cfg["generation"]["generators"][g]
        if spec["provider"] != "ollama":
            continue
        window = spec["num_ctx"]
        by_cond = defaultdict(list)
        for (qid, c), r in records.items():
            by_cond[c].append((r.get("usage") or {}).get("prompt_tokens") or 0)
        out[g] = {"window": window, "max_output": max_out, "by_condition": {
            c: {"max_prompt": int(max(v)), "median_prompt": float(np.median(v)),
                "n_over": int(sum(x > window - max_out for x in v)), "n": len(v)} for c, v in by_cond.items()}}
    return out


def judge_agreement(primary: dict, secondary: dict) -> dict:
    keys = sorted(set(primary) & set(secondary))
    a = [primary[k]["score"] for k in keys]
    b = [secondary[k]["score"] for k in keys]
    if not keys:
        return {"n": 0}
    return {"n": len(keys), "exact_agreement": float(np.mean([x == y for x, y in zip(a, b)])),
            "kappa_quadratic": stats.cohen_kappa(a, b, [0, 1, 2], "quadratic"),
            "kappa_binary_correct": stats.cohen_kappa([x == 2 for x in a], [y == 2 for y in b], [False, True]),
            "confusion": {f"{x}->{y}": c for (x, y), c in Counter(zip(a, b)).items()}}


def leakage_screen(questions, chunks, n: int = 8) -> dict:
    """Word n-gram overlap between each question/reference and the retrieval corpus."""
    def grams(text):
        words = re.findall(r"[a-z0-9]+", text.lower())
        return {tuple(words[i:i + n]) for i in range(len(words) - n + 1)}
    corpus_grams = set()
    for chunk in chunks:
        corpus_grams |= grams(chunk["text"])
    flagged_q, flagged_ref = [], []
    for q in questions:
        if grams(q["question"]) & corpus_grams:
            flagged_q.append(q["question_id"])
        if any(grams(ref) & corpus_grams for ref in q["references"]):
            flagged_ref.append(q["question_id"])
    return {"ngram": n, "questions_with_overlap": flagged_q, "references_with_overlap": flagged_ref}


PRICES_PER_MILLION = {
    # Published off-peak prices on 2026-12-08 (api-docs.deepseek.com/quick_start/pricing); all DeepSeek
    # requests in this study were sent outside the peak windows (01:00-04:00, 06:00-10:00 UTC, weekdays).
    "deepseek-flash": {"cache_hit": 0.003, "cache_miss": 0.15, "output": 0.60},
    "gpt-5-mini": {"cache_hit": 0.025, "cache_miss": 0.25, "output": 2.00},
}


def _deepseek_peak(timestamp: str) -> bool:
    """DeepSeek's peak pricing window: 01:00-04:00 and 06:00-10:00 UTC, Monday to Friday."""
    from datetime import datetime, timezone

    t = datetime.fromisoformat(timestamp).astimezone(timezone.utc)
    h = t.hour + t.minute / 60
    return t.weekday() < 5 and (1 <= h < 4 or 6 <= h < 10)


def cost_summary(cfg) -> dict:
    out = {}
    from .analysis_names import GENERATOR_NAMES, JUDGE_NAMES

    logs = [(f"Generation, {GENERATOR_NAMES[g]}", EXP / "generations" / f"{g}.jsonl", spec["model"],
             spec["provider"] == "ollama") for g, spec in cfg["generation"]["generators"].items()]
    logs += [(f"{kind.capitalize()} judging, {JUDGE_NAMES[j]}", EXP / "judgments" / f"{kind}s.{j}.jsonl", spec["model"], False)
             for j, spec in cfg["judging"]["judges"].items() for kind in ("answer", "passage")]
    for label, path, model, local in logs:
        if not path.exists():
            continue
        ok = [r for r in read_jsonl(path) if r["status"] == "ok"]
        if not ok:
            continue
        def tokens(r):
            u = r.get("usage") or {}
            hit = u.get("prompt_cache_hit_tokens") or (u.get("prompt_tokens_details") or {}).get("cached_tokens") or 0
            return (u.get("prompt_tokens") or 0), hit, (u.get("completion_tokens") or 0)

        price = PRICES_PER_MILLION.get(model)
        prompt = completion = 0
        usd = 0.0
        for r in ok:
            p_tok, hit, c_tok = tokens(r)
            prompt += p_tok
            completion += c_tok
            billed = (r.get("usage") or {}).get("cost")
            if billed is not None:  # OpenRouter reports the amount actually charged for each request
                usd += float(billed)
            elif price:
                # DeepSeek charges double in its peak windows; other priced models have one rate.
                factor = 2.0 if model.startswith("deepseek") and _deepseek_peak(r["completed_at"]) else 1.0
                usd += factor * ((p_tok - hit) * price["cache_miss"] + hit * price["cache_hit"] + c_tok * price["output"]) / 1e6
        out[label] = {"requests": len(ok), "prompt_tokens": prompt, "completion_tokens": completion,
                      "usd": round(usd, 4) if (price or any((r.get("usage") or {}).get("cost") is not None for r in ok))
                      else ("0 (local)" if local else "0 (free tier)")}
        if model.startswith("deepseek"):
            out[label]["peak_hour_requests"] = sum(_deepseek_peak(r["completed_at"]) for r in ok)
    return out


# ---------------------------------------------------------------------------------------------
def fmt_ci(triple, pct=True, digits=1) -> str:
    m, lo, hi = triple
    if any(math.isnan(v) for v in (m, lo, hi)):
        return "--"
    scale = 100 if pct else 1
    return f"{m * scale:.{digits}f} [{lo * scale:.{digits}f}, {hi * scale:.{digits}f}]"


def main() -> int:
    cfg = config()
    A = cfg["analysis"]
    questions = read_jsonl(EXP / "questions.jsonl")
    retrieval = {row["question_id"]: row["results"] for row in read_jsonl(EXP / "retrieval.jsonl")}
    chunks = load_chunks()
    judges = cfg["judging"]["judges"]
    primary = cfg["judging"].get("primary_answer_judge")
    passage_judge = cfg["judging"].get("primary_passage_judge")
    generators = [g for g in cfg["generation"]["generators"] if (EXP / "generations" / f"{g}.jsonl").exists()]
    generations = {g: load_generations(g) for g in generators}
    results = {
        "inputs": {p: sha256_path(EXP / p) for p in ("questions.jsonl", "retrieval.jsonl", "corpus/chunks.jsonl")},
        "dataset": {"distinct_questions": len(questions), "by_topic": dict(Counter(q["topic"] for q in questions)),
                    "by_difficulty": dict(Counter(q["difficulty"] for q in questions)),
                    "with_multiple_references": sum(len(q["references"]) > 1 for q in questions)},
        "corpus": json.loads((EXP / "corpus" / "manifest.json").read_text()),
        "leakage": leakage_screen(questions, chunks),
    }
    for path in sorted((EXP / "judgments").glob("*.jsonl")) if (EXP / "judgments").exists() else []:
        results["inputs"][str(path.relative_to(EXP))] = sha256_path(path)
    for g in generators:
        results["inputs"][f"generations/{g}.jsonl"] = sha256_path(EXP / "generations" / f"{g}.jsonl")
        results.setdefault("generation_status", {})[g] = {
            "requests_ok": len(generations[g]),
            "finish_reasons": dict(Counter(r["finish_reason"] for r in generations[g].values())),
        }

    results["ablation_sensitivity"] = ablation_sensitivity(retrieval)
    if passage_judge:
        primary_passages, _ = load_passage_judgments(passage_judge)
        for other in judges:
            if other == passage_judge or not (EXP / "judgments" / f"passages.{other}.jsonl").exists():
                continue
            other_passages, _ = load_passage_judgments(other)
            keys = sorted(set(primary_passages) & set(other_passages))
            if keys:
                a = [primary_passages[k] for k in keys]
                b = [other_passages[k] for k in keys]
                results.setdefault("passage_judge_agreement", {})[other] = {
                    "n": len(keys), "exact_agreement": float(np.mean([x == y for x, y in zip(a, b)])),
                    "kappa_quadratic": stats.cohen_kappa(a, b, [0, 1, 2], "quadratic"),
                    "kappa_binary_useful": stats.cohen_kappa([x == 2 for x in a], [y == 2 for y in b], [False, True])}
    if passage_judge:
        scores, problems = load_passage_judgments(passage_judge)
        results["retrieval"] = retrieval_analysis(questions, retrieval, scores, cfg["retrieval"]["k"], A)
        results["retrieval"]["judge"], results["retrieval"]["parse_problems"] = passage_judge, dict(problems)
        # Re-run RQ1 on each other judge's grades: does the conclusion depend on the judge?
        for other in results.get("passage_judge_agreement", {}):
            other_scores, _ = load_passage_judgments(other)
            block = retrieval_analysis(questions, retrieval, other_scores, cfg["retrieval"]["k"], A)
            if block["n_judged_questions"] >= MIN_ROBUSTNESS_QUESTIONS:
                results.setdefault("retrieval_robustness", {})[other] = block

    if primary:
        grades, ref_flags, problems = load_answer_judgments(primary)
        results["answer_judge"] = {"judge": primary, "model": judges[primary]["model"], "parse_problems": dict(problems)}
        results["generation"] = {}
        for g in generators:
            spec = cfg["generation"]["generators"][g]
            core = spec["conditions"]
            graded_q = [q["question_id"] for q in questions if all((g, q["question_id"], c) in grades for c in core)]
            # An extended condition enters the analysis only when it is graded for every core-graded question,
            # so that all paired comparisons use one fixed set of questions.
            extended = [c for c in spec.get("extended_conditions", [])
                        if graded_q and all((g, qid, c) in grades for qid in graded_q)]
            if graded_q:
                results["generation"][g] = generation_analysis(questions, g, grades, generations[g], core + extended, A)
        flagged = Counter(qid for (g, qid), flag in ref_flags.items() if flag)
        results["reference_audit"] = {"questions_flagged_by_any_batch": sorted(flagged),
                                      "n_flagged": len(flagged)}
        audit_path = EXP / "reference_audit.json"
        if audit_path.exists():
            items = {i["question_id"]: i for i in json.loads(audit_path.read_text())["items"]}
            reviewed = [items[q] for q in sorted(flagged) if q in items]
            results["reference_audit"].update({
                "verdicts": dict(Counter(i["verdict"] for i in reviewed)),
                "unreviewed": sorted(q for q in flagged if q not in items), "items": reviewed})
        results["metric_validity"] = metric_validity(questions, generators, grades, generations,
                                                     A["bootstrap_resamples"], A["bootstrap_seed"])
        results["position_effect"] = position_effect(grades)
        if passage_judge:
            results["retrieval_success_effect"] = retrieval_success_effect(
                questions, results["generation"], grades, retrieval, scores, cfg)
        results["context_use"] = context_use(questions, results["generation"], grades, generations, retrieval,
                                             {c["chunk_id"]: c["text"] for c in chunks}, cfg)
        results["context_fit"] = context_fit(generations, cfg)
        results["blinding"] = blinding_check(questions, results["generation"], grades, generations, cfg)
        for other in judges:
            if other != primary:
                other_grades, _, other_problems = load_answer_judgments(other)
                if other_grades:
                    results.setdefault("judge_agreement", {})[other] = {
                        **judge_agreement(grades, other_grades), "parse_problems": dict(other_problems)}
                    # Robustness: do the condition comparisons hold when the second judge grades?
                    for g in generators:
                        conds = [c for c in results["generation"].get(g, {}).get("conditions", {})]
                        if conds and any((g, qid, conds[0]) in other_grades for qid in (q["question_id"] for q in questions)):
                            block = generation_analysis(questions, g, other_grades, generations[g], conds, A)
                            if block["n_questions"] >= MIN_ROBUSTNESS_QUESTIONS:
                                results.setdefault("judge_robustness", {}).setdefault(other, {})[g] = block
        if (EXP / "human" / "labels.jsonl").exists():
            results["human_validation"] = human_validation(
                read_jsonl(EXP / "human" / "labels.jsonl"),
                {j: load_answer_judgments(j)[0] for j in judges if j != "openai_reshuffled"})

    results["cost"] = cost_summary(cfg)
    from . import provenance
    results["openrouter_provenance"] = provenance.summary()
    write_json(EXP / "analysis" / "results.json", results)
    from .report import write_report

    write_report(results, cfg, OUT_TEX)
    print(f"wrote {EXP / 'analysis' / 'results.json'} and {OUT_TEX}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
