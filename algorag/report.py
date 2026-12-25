"""Render analysis results as LaTeX macros, tables and figures. No number is typed by hand."""

from __future__ import annotations

import math
import re
from pathlib import Path

from .analysis_names import JUDGE_NAMES, CONDITION_NAMES, GENERATOR_NAMES, RETRIEVER_NAMES, TOPIC_NAMES


METRIC_LABELS = {"bleu4": "BLEU-4 (sentence)", "chrf": "chrF", "rouge_1": "ROUGE-1 F1", "rouge_2": "ROUGE-2 F1",
                 "rouge_l": "ROUGE-L F1", "embedding_cosine": "Embedding cosine",
                 "v1_heuristic": "Structure heuristic", "rubric6": "Six-criterion rubric",
                 "words": "Answer length (words)"}


def _macro_name(*parts: str) -> str:
    words = re.split(r"[^A-Za-z0-9]+", " ".join(parts))
    name = "".join(w[:1].upper() + w[1:] for w in words if w)
    digits = {"0": "Zero", "1": "One", "2": "Two", "3": "Three", "4": "Four", "5": "Five", "6": "Six",
              "7": "Seven", "8": "Eight", "9": "Nine"}
    return "".join(digits.get(ch, ch) for ch in name)


def _signed(text: str) -> str:
    """Typeset a leading minus as a minus sign, not a hyphen (macros are used in text mode)."""
    return "\\ensuremath{-}" + text[1:] if text.startswith("-") else text


def _pct(x: float, digits: int = 1) -> str:
    if x is None or math.isnan(x):
        return "--"
    text = f"{100 * x:.{digits}f}"
    return _signed("0.0" if text == "-0.0" else text)


def _spct(x: float, digits: int = 1) -> str:
    """Signed percentage-point difference: an explicit + for positive values."""
    text = _pct(x, digits)
    return "+" + text if text not in ("--",) and not text.startswith("\\ensuremath{-}") and float(f"{100 * x:.{digits}f}") > 0 else text


def _snum(x: float, digits: int = 3) -> str:
    text = _num(x, digits)
    return "+" + text if text not in ("--",) and not text.startswith("\\ensuremath{-}") and float(f"{x:.{digits}f}") > 0 else text


def _num(x: float, digits: int = 2) -> str:
    if x is None or (isinstance(x, float) and math.isnan(x)):
        return "--"
    text = f"{x:.{digits}f}"
    return _signed(text.replace("-", "", 1) if float(text) == 0 else text)


def _ci(t, pct=True, digits=1) -> str:
    f = (lambda v: _pct(v, digits)) if pct else (lambda v: _num(v, digits))
    return f"{f(t[0])} \\,[{f(t[1])}, {f(t[2])}]"


def _p(p: float) -> str:
    if p is None or math.isnan(p):
        return "--"
    return "$<$0.001" if p < 0.001 else f"{p:.3f}"


def write_report(results: dict, cfg: dict, out: Path) -> None:
    out.mkdir(parents=True, exist_ok=True)
    for stale in [*out.glob("table_*.tex"), *out.glob("fig_*.pdf")]:
        stale.unlink()  # every table and figure is regenerated; none may survive from an older run
    macros: dict[str, str] = {}
    ds = results["dataset"]
    macros["NQuestions"] = str(ds["distinct_questions"])
    macros["NMultiRef"] = str(ds["with_multiple_references"])
    for topic, n in ds["by_topic"].items():
        macros[_macro_name("N", TOPIC_NAMES[topic])] = str(n)
    corpus = results["corpus"]
    macros["NChunks"] = f"{corpus['n_chunks']:,}"
    for s in corpus["sources"]:
        macros[_macro_name("Chunks", s["source_id"])] = f"{s['chunks']:,}"
        macros[_macro_name("Words", s["source_id"])] = f"{s['words']:,}"
        macros[_macro_name("Pages", s["source_id"])] = str(s["pages_with_text"])
    leak = results["leakage"]
    macros["NLeakQuestions"] = str(len(leak["questions_with_overlap"]))
    macros["NLeakReferences"] = str(len(leak["references_with_overlap"]))

    tables: dict[str, str] = {}
    if results.get("retrieval"):
        r = results["retrieval"]
        macros["NRetrievalJudged"] = str(r["n_judged_questions"])
        rows = []
        for name, label in RETRIEVER_NAMES.items():
            m = r["by_retriever"][name]
            rows.append(f"{label} & {_ci(m['precision_at_k'])} & {_ci(m['success_at_k'])} & {_ci(m['ndcg_at_k'], pct=False, digits=3)} \\\\")
            macros[_macro_name("Ret", name, "Ndcg")] = _num(m["ndcg_at_k"][0], 3)
            macros[_macro_name("Ret", name, "Success")] = _pct(m["success_at_k"][0])
            macros[_macro_name("Ret", name, "Precision")] = _pct(m["precision_at_k"][0])
        tables["retrieval"] = "\n".join([
            "\\begin{tabular}{lccc}", "\\toprule",
            "Retriever & P@4 (\\%) & Success@4 (\\%) & nDCG@4 \\\\", "\\midrule", *rows, "\\bottomrule", "\\end{tabular}"])
        crow = []
        for key, t in r["ndcg_contrasts"].items():
            a, b = key.split(" - ")
            crow.append(f"{RETRIEVER_NAMES[a]} $-$ {RETRIEVER_NAMES[b]} & {_ci(t, pct=False, digits=3)} \\\\")
            macros[_macro_name("RetDiff", a, b)] = _snum(t[0], 3)
        tables["retrieval_contrasts"] = "\n".join([
            "\\begin{tabular}{lc}", "\\toprule", "Contrast & $\\Delta$ nDCG@4 [95\\% CI] \\\\", "\\midrule",
            *crow, "\\bottomrule", "\\end{tabular}"])

    if results.get("generation"):
        rows = []
        for g, block in results["generation"].items():
            gname = GENERATOR_NAMES[g]
            macros[_macro_name("N", g, "Judged")] = str(block["n_questions"])
            rows.append(f"\\multicolumn{{5}}{{l}}{{\\textit{{{gname}}} ($n={block['n_questions']}$ questions)}} \\\\")
            for c, m in block["conditions"].items():
                rows.append(f"\\quad {CONDITION_NAMES[c]} & {_ci(m['correct'])} & {_ci(m['at_least_partial'])} & "
                            f"{m['truncated']} & {_num(m['median_output_tokens'], 0)} \\\\")
                macros[_macro_name(g, c, "Correct")] = _pct(m["correct"][0])
                macros[_macro_name(g, c, "CorrectLo")] = _pct(m["correct"][1])
                macros[_macro_name(g, c, "CorrectHi")] = _pct(m["correct"][2])
                macros[_macro_name(g, c, "Partial")] = _pct(m["at_least_partial"][0])
                macros[_macro_name(g, c, "Truncated")] = str(m["truncated"])
            rows.append("\\midrule")
        tables["generation"] = "\n".join([
            "\\begin{tabular}{lcccc}", "\\toprule",
            "Condition & Correct (\\%) & $\\geq$ Partial (\\%) & Truncated & Median tokens \\\\", "\\midrule",
            *rows[:-1], "\\bottomrule", "\\end{tabular}"])
        crow = []
        for g, block in results["generation"].items():
            for key, c in block["contrasts"].items():
                a, b = key.split(" vs ")
                star = "" if c["primary"] else "$^\\dagger$"
                crow.append(f"{GENERATOR_NAMES[g].split()[0]} & {CONDITION_NAMES[a]} vs {CONDITION_NAMES[b]}{star} & "
                            f"{_ci(c['diff_correct'])} & {c['a_only']}/{c['b_only']} & {_p(c['p_mcnemar'])} & "
                            f"{_p(c.get('p_holm', float('nan')))} \\\\")
                macros[_macro_name(g, "Diff", a, b)] = _spct(c["diff_correct"][0])
                macros[_macro_name(g, "Diff", a, b, "Lo")] = _pct(c["diff_correct"][1])
                macros[_macro_name(g, "Diff", a, b, "Hi")] = _pct(c["diff_correct"][2])
                macros[_macro_name(g, "P", a, b)] = _p(c.get("p_holm", c["p_mcnemar"]))
        tables["contrasts"] = "\n".join([
            "\\begin{tabular}{llcccc}", "\\toprule",
            "Gen. & Contrast & $\\Delta$ correct (pp) & Discordant & $p$ & $p_{\\text{Holm}}$ \\\\", "\\midrule",
            *crow, "\\bottomrule", "\\end{tabular}"])
        # Per-topic correctness for each generator: topics x conditions
        for g, block in results["generation"].items():
            conds = list(block["conditions"])
            head = " & ".join(CONDITION_NAMES[c] for c in conds)
            trow = []
            for t, label in TOPIC_NAMES.items():
                cells = [_pct(block["conditions"][c]["by_topic"].get(t, float("nan")), 0) for c in conds]
                trow.append(f"{label} ({ds['by_topic'][t]}) & " + " & ".join(cells) + " \\\\")
            tables[f"topics_{g}"] = "\n".join([
                "\\begin{tabular}{l" + "c" * len(conds) + "}", "\\toprule", f"Topic ($n$) & {head} \\\\", "\\midrule",
                *trow, "\\bottomrule", "\\end{tabular}"])

    if results.get("metric_validity"):
        mv = results["metric_validity"]
        names = METRIC_LABELS
        rows = []
        for key, label in names.items():
            m = mv["by_metric"][key]
            places = 0 if key == "words" else 2  # a length in words is shown as a whole number
            rows.append(f"{label} & {_num(m['auroc_correct'], 2)} & {_num(m['spearman_score'], 2)} & "
                        f"{_num(m['mean_correct'], places)} & {_num(m['mean_incorrect'], places)} \\\\")
            macros[_macro_name("Auroc", key)] = _num(m["auroc_correct"], 2)
            macros[_macro_name("Rho", key)] = _num(m["spearman_score"], 2)
            macros[_macro_name("MeanCorrect", key)] = _num(m["mean_correct"], 2)
            macros[_macro_name("MeanIncorrect", key)] = _num(m["mean_incorrect"], 2)
        macros["NValidityAnswers"] = str(mv["n_answers"])
        tables["metric_validity"] = "\n".join([
            "\\begin{tabular}{lcccc}", "\\toprule",
            "Score & AUROC & $\\rho$ & \\multicolumn{2}{c}{Mean if correct / not} \\\\", "\\midrule",
            *rows, "\\bottomrule", "\\end{tabular}"])

    for other, a in results.get("passage_judge_agreement", {}).items():
        macros[_macro_name("PassAgree", other, "N")] = str(a["n"])
        macros[_macro_name("PassAgree", other, "Exact")] = _pct(a["exact_agreement"])
        macros[_macro_name("PassAgree", other, "KappaQ")] = _num(a["kappa_quadratic"], 2)
        macros[_macro_name("PassAgree", other, "KappaBin")] = _num(a["kappa_binary_useful"], 2)
    for other, block in results.get("retrieval_robustness", {}).items():
        macros[_macro_name("RetRobust", other, "N")] = str(block["n_judged_questions"])
        for name, m in block["by_retriever"].items():
            macros[_macro_name("RetRobust", other, name, "Ndcg")] = _num(m["ndcg_at_k"][0], 3)
            macros[_macro_name("RetRobust", other, name, "Success")] = _pct(m["success_at_k"][0])
        for key, (d, lo, hi) in block["ndcg_contrasts"].items():
            a, b = key.split(" - ")
            for suffix, v in (("", d), ("Lo", lo), ("Hi", hi)):
                macros[_macro_name("RetRobust", other, "Diff", a, b) + suffix] = (_snum if not suffix else _num)(v, 3)
    for g, pe in results.get("position_effect", {}).items():
        rates = list(pe["rate_by_position"].values())
        macros[_macro_name("Pos", g, "Min")] = _pct(min(rates))
        macros[_macro_name("Pos", g, "Max")] = _pct(max(rates))
        macros[_macro_name("Pos", g, "Rho")] = _num(pe["spearman_position_correct"], 2)
        if pe.get("chi2_independence_p") is not None:
            macros[_macro_name("Pos", g, "P")] = _p(pe["chi2_independence_p"])
    for source, prov in results.get("openrouter_provenance", {}).items():
        name = {"mistral.jsonl": "Mistral", "answers.haiku.jsonl": "HaikuAnswers",
                "passages.haiku.jsonl": "HaikuPassages"}.get(source)
        if name:
            macros[f"Prov{name}Requests"] = f"{prov['requests']:,}"
            macros[f"Prov{name}Checked"] = f"{prov['checked']:,}"
            macros[f"Prov{name}Providers"] = _tex(", ".join(sorted(prov["providers"])))
            macros[f"Prov{name}Models"] = _tex(", ".join(sorted(prov["models"])))
    if results.get("ablation_sensitivity"):
        arow = []
        for key, m in results["ablation_sensitivity"].items():
            a, b = key.split(" -> ")
            macros[_macro_name("Abl", a, b, "Changed")] = str(m["questions_with_different_set"])
            macros[_macro_name("Abl", a, b, "Jaccard")] = _num(m["mean_jaccard"], 2)
            arow.append(f"{RETRIEVER_NAMES[a]} $\\to$ {RETRIEVER_NAMES[b]} & {m['questions_with_different_set']} "
                        f"& {_num(m['mean_jaccard'], 2)} \\\\")
        tables["ablation_sensitivity"] = "\n".join([
            "\\begin{tabular}{lcc}", "\\toprule", "Change & Top-4 differs ($n$) & Mean Jaccard \\\\", "\\midrule",
            *arow, "\\bottomrule", "\\end{tabular}"])
    for g, by_cond in results.get("retrieval_success_effect", {}).items():
        for c, groups in by_cond.items():
            for k, m in groups.items():
                tag = "Useful" if k == "useful_passage_retrieved" else "NoUseful"
                macros[_macro_name("Mech", g, c, tag, "N")] = str(m["n"])
                macros[_macro_name("Mech", g, c, tag, "Diff")] = _spct(m["diff_correct"])
                if "ci" in m:
                    macros[_macro_name("Mech", g, c, tag, "Lo")] = _pct(m["ci"][1])
                    macros[_macro_name("Mech", g, c, tag, "Hi")] = _pct(m["ci"][2])
    if results.get("generation"):
        from .prompts import ERROR_TYPES
        error_names = {"wrong_final_answer": "Wrong final answer", "invalid_or_missing_justification":
                       "Invalid or missing justification", "misapplied_theorem": "Misapplied theorem",
                       "wrong_asymptotic_class": "Wrong asymptotic class", "arithmetic_or_algebra_error":
                       "Arithmetic or algebra error", "incorrect_algorithm_or_reduction":
                       "Wrong algorithm or reduction", "incomplete_answer": "Incomplete answer",
                       "answers_different_question": "Answers a different question", "truncated": "Truncated"}
        core = ["closed_book", "random_context", "dense", "algorag"]
        gens = [g for g in ("deepseek", "mistral", "gemma") if g in results["generation"]]
        head = " & ".join(f"\\multicolumn{{4}}{{c}}{{{GENERATOR_NAMES[g].split(' (')[0]}}}" for g in gens)
        sub = " & ".join(["CB & Rnd & Dns & Alg"] * len(gens))
        rows = []
        for e in ERROR_TYPES:
            cells = [str(results["generation"][g]["conditions"][c]["error_types"].get(e, 0)) for g in gens for c in core]
            rows.append(f"{error_names[e]} & " + " & ".join(cells) + " \\\\")
        cmid = " ".join(f"\\cmidrule(lr){{{2 + 4 * i}-{5 + 4 * i}}}" for i in range(len(gens)))
        tables["error_types"] = "\n".join([
            f"\\begin{{tabular}}{{@{{}}l{'rrrr' * len(gens)}@{{}}}}", "\\toprule", f" & {head} \\\\", cmid,
            f"Error type & {sub} \\\\", "\\midrule", *rows, "\\bottomrule", "\\end{tabular}"])
    for g, b in results.get("blinding", {}).items():
        for c, n in b["n_referring"].items():
            macros[_macro_name("Refer", g, c)] = str(n)
        macros[_macro_name("Refer", g, "Dropped")] = str(b["n_questions_dropped"])
        w = b.get("without_referring_questions")
        if w:
            macros[_macro_name("Blind", g, "N")] = str(w["n_questions"])
            for key, c in w["contrasts"].items():
                a, bb = key.split(" vs ")
                macros[_macro_name("Blind", g, "Diff", a, bb)] = _spct(c["diff_correct"][0])
                macros[_macro_name("Blind", g, "Diff", a, bb, "Lo")] = _pct(c["diff_correct"][1])
                macros[_macro_name("Blind", g, "Diff", a, bb, "Hi")] = _pct(c["diff_correct"][2])
                macros[_macro_name("Blind", g, "P", a, bb)] = _p(c.get("p_holm", c["p_mcnemar"]))
    cu = results.get("context_use", {}).get("by_generator", {})
    for g, conds in cu.items():
        for c, m in conds.items():
            for key, field in (("Copy", "mean_share"), ("CopyCorrect", "mean_share_correct"),
                               ("CopyNotCorrect", "mean_share_not_correct"), ("CopyMax", "max_share")):
                macros[_macro_name(key, g, c)] = _pct(m[field])
    for g, fit in results.get("context_fit", {}).items():
        macros[_macro_name("Fit", g, "Window")] = f"{fit['window']:,}".replace(",", "{,}")
        macros[_macro_name("Fit", g, "MaxOutput")] = str(fit["max_output"])
        rag = {c: v for c, v in fit["by_condition"].items() if c != "closed_book"}
        macros[_macro_name("Fit", g, "MaxRetrievedPrompt")] = f"{max(v['max_prompt'] for c, v in rag.items() if c != 'random_context'):,}".replace(",", "{,}") if any(c != "random_context" for c in rag) else "--"
        macros[_macro_name("Fit", g, "NOver")] = str(sum(v["n_over"] for v in fit["by_condition"].values()))
    if "reference_audit" in results:
        ra = results["reference_audit"]
        macros["NRefFlagged"] = str(ra["n_flagged"])
        verdicts = ra.get("verdicts", {})
        macros["NRefError"] = str(verdicts.get("error", 0))
        macros["NRefMinor"] = str(verdicts.get("minor", 0))
        macros["NRefFalseAlarm"] = str(verdicts.get("correct", 0))
        macros["NRefUnreviewed"] = str(len(ra.get("unreviewed", [])))
        if ra.get("items"):
            label = {"error": "error", "minor": "minor", "correct": "not confirmed"}
            # question_tex / note_tex: the same text hand-typeset in LaTeX; plain text is escaped otherwise
            rows = [f"{i.get('question_tex') or _tex(i['question'])} & {label[i['verdict']]} & "
                    f"{i.get('note_tex') or _tex(i['note'])} \\\\"
                    for i in sorted(ra["items"], key=lambda i: ("error", "minor", "correct").index(i["verdict"]))]
            rag = ">{\\raggedright\\arraybackslash}"
            tables["reference_audit"] = "\n".join([
                f"\\begin{{tabular}}{{{rag}p{{0.24\\linewidth}}l{rag}p{{0.56\\linewidth}}}}", "\\toprule",
                "Question & Verdict & Finding \\\\", "\\midrule", *rows, "\\bottomrule", "\\end{tabular}"])
    for other, agreement in results.get("judge_agreement", {}).items():
        macros[_macro_name("Agree", other, "N")] = str(agreement["n"])
        for g, block in results.get("judge_robustness", {}).get(other, {}).items():
            macros[_macro_name("Robust", other, g, "N")] = str(block["n_questions"])
            for c, m in block["conditions"].items():
                macros[_macro_name("Robust", other, g, c, "Correct")] = _pct(m["correct"][0])
            for key, c in block["contrasts"].items():
                a, b = key.split(" vs ")
                macros[_macro_name("Robust", other, g, "Diff", a, b)] = _spct(c["diff_correct"][0])
                macros[_macro_name("Robust", other, g, "Diff", a, b, "Lo")] = _pct(c["diff_correct"][1])
                macros[_macro_name("Robust", other, g, "Diff", a, b, "Hi")] = _pct(c["diff_correct"][2])
                macros[_macro_name("Robust", other, g, "P", a, b)] = _p(c.get("p_holm", c["p_mcnemar"]))
        macros[_macro_name("Agree", other, "Unparsed")] = str(sum(agreement.get("parse_problems", {}).values()))
        if agreement["n"]:
            macros[_macro_name("Agree", other, "Exact")] = _pct(agreement["exact_agreement"])
            macros[_macro_name("Agree", other, "KappaQ")] = _num(agreement["kappa_quadratic"], 2)
            macros[_macro_name("Agree", other, "KappaBin")] = _num(agreement["kappa_binary_correct"], 2)
    hv = results.get("human_validation")
    if hv:
        macros["HumanItems"] = str(hv["n_items"])
        macros["HumanMultiRated"] = str(hv["n_multi_rated"])
        macros["HumanRaters"] = str(hv["n_raters"])
        macros["HumanGrades"] = str(hv["n_grades"])
        macros["HumanAlpha"] = _num(hv["alpha_ordinal"], 2)
        macros["HumanAlphaCorrect"] = _num(hv["alpha_correct"], 2)
        rows = []
        for j, v in hv["judges"].items():
            macros[_macro_name("Human", j, "AlphaWith")] = _num(v["alpha_with_judge"], 2)
            macros[_macro_name("Human", j, "AlphaHumans")] = _num(v["alpha_humans_only"], 2)
            macros[_macro_name("Human", j, "Majority")] = _pct(v["majority_agreement_correct"])
            macros[_macro_name("Human", j, "KappaQ")] = _num(v["kappa_quadratic_vs_each_rater"], 2)
            macros[_macro_name("Human", j, "N")] = str(v["n_items"])
            rows.append(f"{JUDGE_NAMES[j]} & {v['n_items']} & {_num(v['alpha_humans_only'], 2)} & "
                        f"{_num(v['alpha_with_judge'], 2)} & {_num(v['kappa_quadratic_vs_each_rater'], 2)} & "
                        f"{_pct(v['majority_agreement_correct'])} \\\\")
        tables["human_validation"] = "\n".join([
            "\\begin{tabular}{@{}lrrrrr@{}}", "\\toprule",
            "Judge & Items & $\\alpha$ humans & $\\alpha$ + judge & $\\kappa_q$ & Majority (\\%) \\\\",
            "\\midrule", *rows, "\\bottomrule", "\\end{tabular}"])

    _v1_replay(out)
    if hv:
        status = (f"{hv['n_raters']} raters contributed {hv['n_grades']} grades on {hv['n_items']} answers "
                  f"({hv['n_multi_rated']} graded by at least two raters).")
    else:
        status = "No human grades have been imported yet."
    (out / "human_status.tex").write_text(status + "\n", encoding="utf-8")
    cost_rows = []
    for name, c in results.get("cost", {}).items():
        usd = c["usd"] if isinstance(c["usd"], str) else f"{c['usd']:.2f}"
        cost_rows.append(f"{name} & {c['requests']:,} & {c['prompt_tokens']:,} & {c['completion_tokens']:,} & {usd} \\\\")
    (out / "cost.tex").write_text(
        "\\begin{center}\\small\\begin{tabular}{lrrrr}\\toprule\n"
        "Stage & Requests & Prompt tokens & Output tokens & Cost (USD) \\\\\\midrule\n"
        + "\n".join(cost_rows) + "\n\\bottomrule\\end{tabular}\\end{center}\n"
        "Counts include every successful request made, including runs superseded when the corpus was rebuilt "
        "or a setting changed. OpenRouter costs (Mistral, Claude) are the amounts billed per request; "
        "DeepSeek and OpenAI costs use the providers' published prices at run time" + _peak_note(results) +
        ". Per-request token counts and latencies are archived with each response.\n", encoding="utf-8")
    lines = ["% Generated by algorag/report.py from experiments/analysis/results.json. Do not edit."]
    lines += [f"\\newcommand{{\\{k}}}{{{v}}}" for k, v in sorted(macros.items())]
    (out / "macros.tex").write_text("\n".join(lines) + "\n", encoding="utf-8")
    for name, body in tables.items():
        (out / f"table_{name}.tex").write_text("% Generated; do not edit.\n" + body + "\n", encoding="utf-8")
    from .figures import draw_all
    draw_all(results, out, png_dir=Path(__file__).resolve().parents[1] / "docs" / "figures")


def _v1_replay(out: Path) -> None:
    """Macros for the v1 correction, from the archival replay (evaluation/replay.py) output."""
    import json

    root = Path(__file__).resolve().parents[1]
    a = json.loads((root / "audit" / "v1" / "replay" / "aggregates.json").read_text(encoding="utf-8"))
    m = a["mean_row_overlap"]
    macros = {
        "VOneRows": a["response_rows"], "VOneDistinct": a["distinct_question_strings"],
        "VOneDuplicateGroups": a["duplicate_groups"], "VOneCorpusBleu": f"{a['corpus_bleu_4']:.4f}",
        "VOneRougeOne": f"{m['rouge_1_f1']:.4f}", "VOneRougeL": f"{m['rouge_l_f1']:.4f}",
        "VOneWordOverlap": f"{m['lexical_set_overlap_max']:.4f}",
        "VOneHeuristic": f"{a['mean_structure_heuristic']:.4f}",
        "VOneExampleRows": a["example_indicator_rows"], "VOneNotationRows": a["max_notation_indicator_rows"],
        "VOneMedianWords": a["answer_word_counts"]["median_candidate"],
        "VOneMedianRefWords": a["answer_word_counts"]["median_reference"],
        "VOneBleuSignature": a["corpus_bleu_signature"].replace("|", "\\textbar{}"),
    }
    lines = ["% Generated by algorag/report.py from audit/v1/replay/aggregates.json (v1 replay). Do not edit."]
    lines += [f"\\newcommand{{\\{k}}}{{{v}}}" for k, v in sorted(macros.items())]
    (out / "v1_replay.tex").write_text("\n".join(lines) + "\n", encoding="utf-8")


def _peak_note(results: dict) -> str:
    peak = [c["peak_hour_requests"] for c in results.get("cost", {}).values() if "peak_hour_requests" in c]
    if not peak:
        return ""
    if sum(peak) == 0:
        return " (DeepSeek off-peak rates: no DeepSeek request completed in a peak-price window)"
    return f" (DeepSeek: {sum(peak)} requests completed in peak-price windows and are priced at the doubled peak rate)"


def _tex(text: str) -> str:
    """Escape plain text for LaTeX and typeset common mathematical notation."""
    for a, b in [("\\", "\\textbackslash{}"), ("&", "\\&"), ("%", "\\%"), ("$", "\\$"), ("#", "\\#"),
                 ("_", "\\_"), ("{", "\\{"), ("}", "\\}"), ("~", "\\textasciitilde{}")]:
        text = text.replace(a, b)
    text = re.sub(r"\\_\\\{([^}]*)\\\}", lambda m: "\\textsubscript{" + m.group(1) + "}", text)  # x_{i=1}
    text = re.sub(r"(\w|\)|\})\^(\\\{[^}]*\\\}|\([^()]*\)|\w+(?:\.\w+)?)", lambda m: m.group(1) + "\\textsuperscript{" +
                  m.group(2).replace("\\{", "").replace("\\}", "").strip("()") + "}", text)
    text = text.replace("^", "\\textasciicircum{}")  # anything left: print it, never break the build
    for a, b in [("Ω", "$\\Omega$"), ("Θ", "$\\Theta$"), (">=", "$\\geq$"), ("<=", "$\\leq$"), (" < ", " $<$ "),
                 (" > ", " $>$ "), ("Omega(", "$\\Omega$("), ("Theta(", "$\\Theta$(")]:
        text = text.replace(a, b)
    return text
