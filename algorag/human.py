"""Human validation of the LLM judges.

Design (fixed before any human grade is seen):
  * 40 answers per generator, sampled with a fixed seed and stratified by the primary judge's score so that
    enough partially correct and incorrect answers are included (quotas below; a shortfall in a stratum is
    filled from the next one).
  * The 120 items are dealt into 3 sets of 40, balanced over generator and stratum; each set is graded
    independently by at least two raters who have passed a university algorithms course.
  * Raters see the question, the (unverified) reference answers and one answer. They never see which
    system or condition produced it, nor any judge's grade. They use the judge's 0/1/2 correctness scale.

    python -m algorag.human packet           # writes experiments/human/{items,key}.json, the guide and the form script
    python -m algorag.human import <csv>...  # Google Forms response exports, one per set
"""
from __future__ import annotations

import argparse
import csv
import json
import re
from collections import defaultdict
from pathlib import Path
from random import Random

from .pipeline import EXP, current_generations, read_jsonl, write_json, write_jsonl

HUMAN = EXP / "human"
SEED = 11
PER_GENERATOR = 40
QUOTA = {0: 8, 1: 10, 2: 22}  # per generator, by the primary judge's score
N_SETS = 3
CHUNK = 3500  # Google Forms description text is split into pieces of at most this many characters

SCALE = [
    ("2", "Correct: the final result is right and the reasoning has no substantive error or gap "
          "(minor slips that do not affect the argument are fine)."),
    ("1", "Partially correct: the main result is right but the reasoning has a substantive error or gap, "
          "or only part of a multi-part question is answered correctly."),
    ("0", "Incorrect: the final result is wrong, the argument is fundamentally flawed, the answer stops "
          "before reaching a result, or the question is not answered."),
]

GUIDE = """Thank you for helping to check the grading in this study.

You will see {n} short exam-style questions on algorithms and complexity. For each one you see the question, a reference answer, and one answer written by a computer system. Please grade the mathematical correctness of the answer on this scale:

{scale}

Please note:
- Grade correctness only. Ignore style, formatting, length and politeness.
- The reference answers were written by a person and have NOT been checked; some contain mistakes. Work the problem yourself and do not trust the reference. If you think the reference is wrong, say so in the optional question below the grade.
- Grade each answer on its own. Do not try to guess which system wrote it.
- Do not use AI tools, search engines or other people while grading. A textbook or your own notes are fine.
- Notation is plain text: ^ means a power (2^n), log means a logarithm, and Theta, Omega, O are the usual asymptotic notations.

It takes about an hour. You can stop and continue later only if you keep the tab open, so please set aside an uninterrupted hour.
"""


# ---------------------------------------------------------------------------------------------
def _primary_grades() -> dict:
    from .analysis import load_answer_judgments
    from .pipeline import config

    grades, _, _ = load_answer_judgments(config()["judging"]["primary_answer_judge"])
    return grades


def sample_items(grades: dict, generators: list[str], seed: int = SEED) -> list[tuple]:
    """(generator, question_id, condition) keys, stratified by the primary judge's score."""
    rng = Random(seed)
    chosen = []
    for g in generators:
        strata = defaultdict(list)
        for key, grade in sorted(grades.items()):
            if key[0] == g:
                strata[grade["score"]].append(key)
        taken, short, used = [], 0, set()  # used: question ids, so no question appears twice per generator
        for score in (0, 1, 2):
            want = QUOTA[score] + short
            pool = list(strata[score])
            rng.shuffle(pool)
            pick = []
            for key in pool:
                if len(pick) == want:
                    break
                if key[1] not in used:
                    pick.append(key)
                    used.add(key[1])
            short = want - len(pick)
            taken += [(k, score) for k in pick]
        if len(taken) != PER_GENERATOR:
            raise ValueError(f"{g}: only {len(taken)} answers available")
        chosen += [(k, g, s) for k, s in taken]
    return chosen


def deal_sets(chosen: list[tuple], seed: int = SEED) -> list[list[tuple]]:
    """Deal items into N_SETS sets so each set gets an even share of every (generator, stratum)."""
    rng = Random(seed + 1)
    by_cell = defaultdict(list)
    for key, g, s in chosen:
        by_cell[(g, s if s is not None else -1)].append(key)
    sets = [[] for _ in range(N_SETS)]
    turn = 0
    for cell in sorted(by_cell):
        keys = by_cell[cell]
        rng.shuffle(keys)
        for key in keys:
            # next set in rotation that does not already hold this question (one exists: at most one
            # answer per generator is sampled for a question, and there are as many sets as generators)
            order = [(turn + i) % N_SETS for i in range(N_SETS)]
            free = [t for t in order if all(k[1] != key[1] for k in sets[t])] or order
            target = min(free, key=lambda t: (len(sets[t]), order.index(t)))
            sets[target].append(key)
            turn += 1
    for s in sets:
        rng.shuffle(s)
    return sets


def _chunks(text: str) -> list[str]:
    parts, current = [], ""
    for para in text.split("\n"):
        while len(para) > CHUNK:
            parts.append((current + "\n" + para[:CHUNK]).strip() if current else para[:CHUNK])
            current, para = "", para[CHUNK:]
        if len(current) + len(para) + 1 > CHUNK:
            parts.append(current.strip())
            current = para
        else:
            current = f"{current}\n{para}" if current else para
    if current.strip():
        parts.append(current.strip())
    return parts or [""]


def build_packet() -> None:
    from .pipeline import config

    generators = list(config()["generation"]["generators"])
    grades = _primary_grades()
    if any(not any(k[0] == g for k in grades) for g in generators):
        raise SystemExit("every generator must be graded by the primary judge first")
    questions = {q["question_id"]: q for q in read_jsonl(EXP / "questions.jsonl")}
    generations = {g: current_generations(g) for g in generators}
    sets = deal_sets(sample_items(grades, generators))

    items, key, n = [], {}, 0
    for set_index, keys in enumerate(sets, 1):
        for generator, qid, condition in keys:
            n += 1
            item_id = f"H{n:03d}"
            q = questions[qid]
            items.append({"item_id": item_id, "set": set_index, "question": q["question"],
                          "references": [r for r in q["references"]],
                          "answer": generations[generator][(qid, condition)]["response_text"].strip()})
            key[item_id] = {"generator": generator, "question_id": qid, "condition": condition,
                            "primary_score": grades[(generator, qid, condition)]["score"]}
    HUMAN.mkdir(parents=True, exist_ok=True)
    write_json(HUMAN / "items.json", {"seed": SEED, "per_generator": PER_GENERATOR, "quota": QUOTA,
                                      "n_sets": N_SETS, "items": items})
    write_json(HUMAN / "key.json", {"note": "never show this file to raters", "items": key})
    scale = "\n".join(f"{s} = {text}" for s, text in SCALE)
    guide = GUIDE.format(n=len(items) // N_SETS, scale=scale)
    (HUMAN / "rater_guide.txt").write_text(guide, encoding="utf-8")
    (HUMAN / "create_forms.gs").write_text(_apps_script(items, guide), encoding="utf-8")
    print(f"wrote {len(items)} items in {N_SETS} sets to {HUMAN}")


def _apps_script(items: list[dict], guide: str) -> str:
    sets = []
    for s in range(1, N_SETS + 1):
        sets.append({"title": f"AlgoRAG answer grading, set {s} of {N_SETS}", "items": [
            {"id": it["item_id"], "question": _chunks(it["question"]),
             "reference": _chunks("\n\n".join(f"Reference {i}: {r}" if len(it["references"]) > 1 else r
                                              for i, r in enumerate(it["references"], 1))),
             "answer": _chunks(it["answer"])} for it in items if it["set"] == s]})
    choices = [f"{s} = {text.split(':')[0]}" for s, text in SCALE]
    return f"""// Creates the {N_SETS} Google Forms for the AlgoRAG human grading, each linked to a response sheet.
// Use: open https://script.google.com, New project, replace the code with this file, Save, Run createForms,
// allow access when asked, then open View > Logs (or Execution log) to copy the form and sheet links.
// Generated by `python -m algorag.human packet`; do not edit the data below by hand.
const GUIDE = {json.dumps(guide)};
const SCALE = {json.dumps([f"{s} = {text}" for s, text in SCALE])};
const CHOICES = {json.dumps(choices)};
const SETS = {json.dumps(sets, ensure_ascii=False)};

function addText_(form, title, pieces) {{
  pieces.forEach(function (piece, i) {{
    form.addSectionHeaderItem().setTitle(pieces.length > 1 ? title + ' (' + (i + 1) + '/' + pieces.length + ')' : title)
        .setHelpText(piece);
  }});
}}

function createForms() {{
  const links = [];
  SETS.forEach(function (set) {{
    const form = FormApp.create(set.title);
    form.setDescription(GUIDE).setProgressBar(true).setShuffleQuestions(false).setCollectEmail(false)
        .setLimitOneResponsePerUser(false).setAllowResponseEdits(false);
    form.addTextItem().setTitle('Rater code').setHelpText('Your initials, e.g. AB. Use the same code if you grade more than one set.')
        .setRequired(true);
    form.addMultipleChoiceItem().setTitle('Background').setChoiceValues([
        'I have passed a university course on algorithms',
        'I have taught or tutored such a course',
        'Neither']).setRequired(true);
    set.items.forEach(function (it) {{
      form.addPageBreakItem().setTitle('Item ' + it.id).setHelpText(SCALE.join('\\n'));
      addText_(form, 'Question', it.question);
      addText_(form, 'Reference answer (written by a person, NOT verified, may contain errors)', it.reference);
      addText_(form, 'Answer to grade', it.answer);
      form.addMultipleChoiceItem().setTitle(it.id + ' grade').setChoiceValues(CHOICES).setRequired(true);
      form.addMultipleChoiceItem().setTitle(it.id + ' reference answer')
          .setChoiceValues(['Looks correct', 'Looks wrong', 'Not sure']).setRequired(false);
      form.addParagraphTextItem().setTitle(it.id + ' comment (optional)');
    }});
    const sheet = SpreadsheetApp.create(set.title + ' (responses)');
    form.setDestination(FormApp.DestinationType.SPREADSHEET, sheet.getId());
    links.push(set.title + '\\n  send to raters: ' + form.getPublishedUrl() + '\\n  responses: ' + sheet.getUrl());
  }});
  Logger.log(links.join('\\n\\n'));
}}
"""


# ---------------------------------------------------------------------------------------------
GRADE_COLUMN = re.compile(r"^(H\d{3}) grade$")


def import_responses(paths: list[str]) -> None:
    """Read Google Forms CSV exports (File > Download > CSV of each response sheet)."""
    key = json.loads((HUMAN / "key.json").read_text())["items"]
    rows = []
    for path in paths:
        with Path(path).open(encoding="utf-8-sig") as handle:
            for response in csv.DictReader(handle):
                rater = response["Rater code"].strip().upper()
                for column, value in response.items():
                    match = GRADE_COLUMN.match(column or "")
                    if not match or not value.strip():
                        continue
                    item = match.group(1)
                    score = int(value.strip()[0])
                    if score not in (0, 1, 2):
                        raise ValueError(f"{path}: {item}: unexpected grade {value!r}")
                    rows.append({"item_id": item, "rater": rater, "score": score,
                                 "background": response.get("Background", ""),
                                 "reference": response.get(f"{item} reference answer", ""),
                                 "comment": response.get(f"{item} comment (optional)", ""), **key[item]})
    seen = set()
    for r in rows:
        if (r["item_id"], r["rater"]) in seen:
            raise ValueError(f"rater {r['rater']} graded {r['item_id']} twice")
        seen.add((r["item_id"], r["rater"]))
    write_jsonl(HUMAN / "labels.jsonl", rows)
    print(f"imported {len(rows)} grades from {len({r['rater'] for r in rows})} raters "
          f"on {len({r['item_id'] for r in rows})} items")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="cmd", required=True)
    sub.add_parser("packet")
    imp = sub.add_parser("import")
    imp.add_argument("csv", nargs="+")
    args = parser.parse_args()
    if args.cmd == "packet":
        build_packet()
    else:
        import_responses(args.csv)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
