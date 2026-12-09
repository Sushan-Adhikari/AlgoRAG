"""Recompute the methodological correction from frozen V1 records without a model call."""

import argparse
import csv
import hashlib
import io
import json
import math
import os
import tempfile
import unicodedata
from collections import Counter, defaultdict
from dataclasses import asdict, dataclass, fields
from pathlib import Path
from statistics import mean, median

from .metrics import AnswerOverlap, EvaluationMetrics, corpus_bleu, score_answer_overlap

ROOT = Path(__file__).resolve().parents[1]
DATASET = "evaluation/test_datasets/exam_questions/evaluation_dataset.json"
RESPONSES = "paper_results/detailed_results_20260103_141816.json"
FREEZE = ROOT / "audit" / "v1" / "SHA256SUMS"
OUTPUT = ROOT / "audit" / "v1" / "replay"
TOPICS = {
    "asymptotic_analysis": "Asymptotic analysis",
    "divide_and_conquer": "Divide and conquer",
    "dynamic_programming": "Dynamic programming",
    "graph_algorithms": "Graph algorithms",
    "np_completeness": "NP-completeness",
    "recurrence_relations": "Recurrence relations",
    "sorting_algorithms": "Sorting algorithms",
}
DUPLICATE_NOTES = {
    40: "Both references obtain 32.",
    41: "Review domain and rewrite reference for the eventual crossing between 9 and 10.",
    42: "Both references give a factor of four.",
    43: "Both references give the fixed-dilation bound O(n).",
    44: "Both references give quadratic worst-case growth.",
    45: "Specify the logarithm base and integer domain. The first reference's equality at n=1 is incorrect.",
    68: "The references agree on growth order. Difficulty labels differ.",
    69: "Both references give 10 as the smallest qualifying integer.",
    70: "Both references give approximately 7746. State the rounding convention.",
}


@dataclass(frozen=True)
class HistoricalRow:
    row: int
    question_id: str
    topic: str
    duplicate_of: int | None
    recorded_success_flag: bool
    nonempty_response: bool
    recorded_wall_seconds: float
    overlap: AnswerOverlap
    structure_heuristic: float
    notation_indicator: float
    example_indicator: float


def _verified_json(relative_path: str, hashes: dict[str, str]) -> list[dict]:
    raw = (ROOT / relative_path).read_bytes()
    if hashlib.sha256(raw).hexdigest() != hashes[relative_path]:
        raise ValueError(f"Frozen input checksum mismatch: {relative_path}")
    rows = json.loads(raw)
    if not isinstance(rows, list) or not rows:
        raise ValueError(f"Expected a non-empty list of rows: {relative_path}")
    return rows


def question_id(question: str) -> str:
    # Preserve mathematical case and compatibility distinctions.
    normalized = " ".join(unicodedata.normalize("NFC", question).split())
    if not normalized:
        raise ValueError("Expected a non-empty question")
    return "q-" + hashlib.sha256(normalized.encode("utf-8")).hexdigest()


def analyze(dataset: list[dict], responses: list[dict]) -> tuple[list[HistoricalRow], dict, list[dict]]:
    if not dataset or len(dataset) != len(responses):
        raise ValueError("Expected equally sized non-empty dataset and response archives")
    scorer = EvaluationMetrics()
    groups = defaultdict(list)
    measured = []
    candidates, references = [], []

    for row, (item, response) in enumerate(zip(dataset, responses, strict=True), 1):
        for key in ("query", "reference_answer", "metadata"):
            if item[key] != response[key]:
                raise ValueError(f"Unaligned {key} at historical row {row}")

        uid = question_id(item["query"])
        answer, reference = response["generated_answer"], item["reference_answer"]
        topic = item["metadata"]["topic"]
        if not reference.strip() or topic not in TOPICS:
            raise ValueError(f"Invalid reference or topic at historical row {row}")

        success = response["success"]
        seconds = response["metrics"]["total_time_ms"] / 1000
        if type(success) is not bool or not math.isfinite(seconds) or seconds < 0:
            raise ValueError(f"Invalid flag or recorded latency at historical row {row}")

        overlap = score_answer_overlap(candidate=answer, reference=reference)
        structure = scorer.compute_pedagogical_quality(answer, {})
        score = structure["overall_pedagogical_score"]
        historical_metrics = response["metrics"]
        if score != historical_metrics["pedagogical_quality"]:
            raise ValueError(f"Historical structure score mismatch at row {row}")
        if overlap.lexical_set_overlap_max != historical_metrics["semantic_similarity"]:
            raise ValueError(f"Historical lexical overlap mismatch at row {row}")
        for computed, key in (
            (overlap.rouge_1_f1, "rouge1_f"),
            (overlap.rouge_2_f1, "rouge2_f"),
            (overlap.rouge_l_f1, "rougeL_f"),
        ):
            if not math.isclose(computed, historical_metrics["rouge"][key], rel_tol=0, abs_tol=1e-12):
                raise ValueError(f"Historical {key} mismatch at row {row}")

        prior = groups[uid]
        measured.append(HistoricalRow(
            row=row,
            question_id=uid,
            topic=topic,
            duplicate_of=prior[0] if prior else None,
            recorded_success_flag=success,
            nonempty_response=bool(answer.strip()),
            recorded_wall_seconds=seconds,
            overlap=overlap,
            structure_heuristic=score,
            notation_indicator=structure["mathematical_notation"],
            example_indicator=structure["has_example"],
        ))
        prior.append(row)
        candidates.append(answer)
        references.append(reference)

    bleu, signature = corpus_bleu(candidates, references)
    summary = {
        "analysis": "archival_replay",
        "metrics_version": "archival-v2.1",
        "response_rows": len(measured),
        "distinct_question_strings": len(groups),
        "duplicate_groups": sum(len(group) > 1 for group in groups.values()),
        "repeated_rows_after_first": len(measured) - len(groups),
        "stored_success_flags_true": sum(row.recorded_success_flag for row in measured),
        "stored_responses_nonempty": sum(row.nonempty_response for row in measured),
        "recorded_wall_seconds": {
            "mean": mean(row.recorded_wall_seconds for row in measured),
            "median": median(row.recorded_wall_seconds for row in measured),
            "min": min(row.recorded_wall_seconds for row in measured),
            "max": max(row.recorded_wall_seconds for row in measured),
        },
        "mean_row_overlap": {
            field.name: mean(getattr(row.overlap, field.name) for row in measured)
            for field in fields(AnswerOverlap)
        },
        "corpus_bleu_4": bleu,
        "corpus_bleu_signature": signature,
        "positive_sentence_bleu_rows": sum(row.overlap.sentence_bleu_max_order_4 > 0 for row in measured),
        "mean_structure_heuristic": mean(row.structure_heuristic for row in measured),
        "example_indicator_rows": sum(row.example_indicator == 1 for row in measured),
        "max_notation_indicator_rows": sum(row.notation_indicator == 1 for row in measured),
        "answer_word_counts": {
            "median_candidate": median(len(answer.split()) for answer in candidates),
            "median_reference": median(len(reference.split()) for reference in references),
        },
        "topics": {
            topic: {
                "response_rows": len(selected),
                "distinct_question_strings": len({row.question_id for row in selected}),
            }
            for topic in TOPICS
            if (selected := [row for row in measured if row.topic == topic])
        },
    }
    duplicate_decisions = [
        {
            "question_id": uid,
            "primary_v1_row": group[0],
            "duplicate_v1_rows": ";".join(map(str, group[1:])),
            "decision": "Group under one ID and retain all response and reference records",
            "reference_status": "Unreviewed for benchmark use",
            "triage_note": DUPLICATE_NOTES.get(group[0], "Review reference variants"),
        }
        for uid, group in groups.items() if len(group) > 1
    ]
    return measured, summary, duplicate_decisions


def _csv_text(rows: list[dict], columns: list[str]) -> str:
    output = io.StringIO(newline="")
    writer = csv.DictWriter(output, fieldnames=columns, lineterminator="\n")
    writer.writeheader()
    writer.writerows(rows)
    return output.getvalue()


def _read_hashes() -> dict[str, str]:
    return dict((path, checksum) for checksum, path in
                (line.split(maxsplit=1) for line in FREEZE.read_text(encoding="utf-8").splitlines()))


def _tex(summary: dict) -> str:
    overlap = summary["mean_row_overlap"]
    values = {
        "ResponseRows": summary["response_rows"],
        "UniqueQuestions": summary["distinct_question_strings"],
        "DuplicateGroups": summary["duplicate_groups"],
        "NonemptyResponses": summary["stored_responses_nonempty"],
        "RecordedSuccessFlags": summary["stored_success_flags_true"],
        "MeanSeconds": f'{summary["recorded_wall_seconds"]["mean"]:.2f}',
        "MedianSeconds": f'{summary["recorded_wall_seconds"]["median"]:.2f}',
        "MinSeconds": f'{summary["recorded_wall_seconds"]["min"]:.2f}',
        "MaxSeconds": f'{summary["recorded_wall_seconds"]["max"]:.2f}',
        "MeanSentenceBleu": f'{overlap["sentence_bleu_max_order_4"]:.4f}',
        "CorpusBleu": f'{summary["corpus_bleu_4"]:.4f}',
        "PositiveBleuRows": summary["positive_sentence_bleu_rows"],
        "RougeOne": f'{overlap["rouge_1_f1"]:.4f}',
        "RougeTwo": f'{overlap["rouge_2_f1"]:.4f}',
        "RougeL": f'{overlap["rouge_l_f1"]:.4f}',
        "LexicalOverlap": f'{overlap["lexical_set_overlap_max"]:.4f}',
        "StructureScore": f'{summary["mean_structure_heuristic"]:.4f}',
        "MaxNotationRows": summary["max_notation_indicator_rows"],
        "ExampleIndicatorRows": summary["example_indicator_rows"],
        "MedianCandidateWords": summary["answer_word_counts"]["median_candidate"],
        "MedianReferenceWords": summary["answer_word_counts"]["median_reference"],
    }
    lines = ["% Generated by evaluation.replay", *(
        rf"\newcommand{{\{name}}}{{{value}}}" for name, value in values.items()
    )]
    lines.append(r"\newcommand{\TopicRows}{%")
    for topic, counts in summary["topics"].items():
        lines.append(f'{TOPICS[topic]} & {counts["response_rows"]} & {counts["distinct_question_strings"]} \\\\')
    lines.append("}")
    return "\n".join(lines) + "\n"


def _atomic_write(path: Path, content: str) -> None:
    with tempfile.NamedTemporaryFile(mode="wb", prefix=".replay-", dir=path.parent, delete=False) as file:
        temporary = Path(file.name)
        try:
            file.write(content.encode("utf-8"))
            file.close()
            os.replace(temporary, path)
        finally:
            temporary.unlink(missing_ok=True)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output-dir", type=Path, default=OUTPUT)
    parser.add_argument("--check", action="store_true", help="Fail if generated artifacts differ")
    args = parser.parse_args()
    hashes = _read_hashes()
    measured, summary, decisions = analyze(_verified_json(DATASET, hashes), _verified_json(RESPONSES, hashes))
    summary["input_sha256"] = {name: hashes[name] for name in (DATASET, RESPONSES)}
    summary["historical_git_revision"] = (FREEZE.parent / "commit_sha.txt").read_text(encoding="utf-8").strip()
    outputs = {
        "aggregates.json": json.dumps(summary, indent=2, allow_nan=False) + "\n",
        "archival_rows.jsonl": "".join(json.dumps(asdict(row), allow_nan=False) + "\n" for row in measured),
        "duplicate_decisions.csv": _csv_text(decisions, [
            "question_id", "primary_v1_row", "duplicate_v1_rows", "decision", "reference_status", "triage_note",
        ]),
        "results.tex": _tex(summary),
    }
    if args.check:
        stale = [name for name, content in outputs.items()
                 if not (path := args.output_dir / name).is_file() or path.read_bytes() != content.encode("utf-8")]
        if stale:
            parser.exit(1, "Missing or stale replay outputs: " + ", ".join(stale) + "\n")
    else:
        args.output_dir.mkdir(parents=True, exist_ok=True)
        for name, content in outputs.items():
            _atomic_write(args.output_dir / name, content)
    print(f"Verified {summary['response_rows']} archived rows across {summary['distinct_question_strings']} question strings.")


if __name__ == "__main__":
    main()
