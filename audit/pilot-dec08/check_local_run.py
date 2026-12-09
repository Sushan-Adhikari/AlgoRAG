"""Verify raw records and recompute matched diagnostics from a local RAG run."""

import argparse
import json
from dataclasses import asdict
from pathlib import Path
from statistics import mean

from .local_run import _digest, _json, _status, _summary
from .metrics import score_answer_overlap


PAIRS = [
    ("zero-shot", "few-shot"),
    ("zero-shot", "dense"),
    ("dense", "dense-normalized"),
    ("dense", "rerank"),
    ("dense-normalized", "rerank-normalized"),
    ("rerank", "rerank-normalized"),
    ("rerank-normalized", "few-shot-rerank-normalized"),
    ("few-shot", "few-shot-rerank-normalized"),
]


def _check_record(record: dict, identity: tuple[str, str], settings: dict) -> None:
    question_id, name = identity
    if (record["question_id"], record["condition"]) != identity:
        raise ValueError(f"Record identity mismatch: {identity}")
    condition = settings["conditions"][name]
    status = record["status"]
    if "request" not in record:
        if status not in {"retrieval_error", "no_context"}:
            raise ValueError(f"Missing request: {identity}")
        return

    payload = record["request"]
    if _digest(_json(payload).encode("utf-8")) != record["request_sha256"]:
        raise ValueError(f"Request digest mismatch: {identity}")
    if {key: value for key, value in payload.items() if key != "messages"} != settings["request_options"]:
        raise ValueError(f"Decoding settings mismatch: {identity}")
    messages = payload["messages"]
    expected_examples = settings["demonstrations"] if condition["few_shot"] else []
    if messages[1:-1] != expected_examples or record["query"] not in messages[-1]["content"]:
        raise ValueError(f"Question or demonstration mismatch: {identity}")
    if condition["retrieval"]:
        if not 1 <= len(record["retrieved"]) <= settings["top_k"]:
            raise ValueError(f"Invalid retrieval count: {identity}")
        for hit in record["retrieved"]:
            if hit["content"] not in messages[-1]["content"]:
                raise ValueError(f"Retrieved passage missing from the request: {question_id}, {name}, {hit['id']}")
    elif record["retrieved"] or "(None supplied.)" not in messages[-1]["content"]:
        raise ValueError(f"No-retrieval condition has context: {identity}")

    if "response" not in record:
        if status not in {"timeout", "generation_error"}:
            raise ValueError(f"Missing raw response: {identity}")
        return
    response = record["response"]
    expected = _status(response) if response.get("model") == payload["model"] else "model_mismatch"
    if status != expected:
        raise ValueError(f"Recorded provider status mismatch: {identity}")
    if status == "completed":
        overlap = asdict(score_answer_overlap(candidate=response["message"]["content"], reference=record["reference"]))
        if overlap != record["overlap"]:
            raise ValueError(f"Recomputed lexical diagnostics differ: {identity}")


def verify(run: Path) -> dict:
    settings = json.loads((run / "run_manifest.json").read_text(encoding="utf-8"))["settings"]
    questions = settings["question_ids"]
    conditions = settings["conditions"]
    records = {}
    for question_id in questions:
        for name in conditions:
            path = run / "items" / f"{question_id}.{name}.json"
            record = json.loads(path.read_text(encoding="utf-8"))
            identity = (question_id, name)
            _check_record(record, identity, settings)
            records[identity] = record

    pair_reports = {}
    for first, second in PAIRS:
        if first not in conditions or second not in conditions:
            continue
        pairs = [(records[q, first], records[q, second]) for q in questions]
        complete = [(a, b) for a, b in pairs if a["status"] == b["status"] == "completed"]
        comparable_retrieval = [(a, b) for a, b in pairs if a.get("retrieved") and b.get("retrieved")]
        report = {"matched_questions": len(pairs), "both_completed": len(complete)}
        if complete:
            report["mean_paired_rouge_l_f1_delta_second_minus_first"] = mean(
                b["overlap"]["rouge_l_f1"] - a["overlap"]["rouge_l_f1"] for a, b in complete
            )
        if comparable_retrieval:
            report["top_k_order_changed"] = sum(
                [hit["id"] for hit in a["retrieved"]] != [hit["id"] for hit in b["retrieved"]]
                for a, b in comparable_retrieval
            )
            report["both_retrieved"] = len(comparable_retrieval)
        pair_reports[f"{first} -> {second}"] = report

    summary = {
        "planned_attempts": len(questions) * len(conditions),
        "recorded_attempts": len(records),
        "conditions": {
            name: _summary([records[q, name] for q in questions], len(questions)) for name in conditions
        },
    }
    stored = json.loads((run / "summary.json").read_text(encoding="utf-8"))
    if stored != summary:
        raise ValueError("Recomputed run summary differs from the stored summary")
    return {
        "verified_attempts": len(records),
        "distinct_questions": len(questions),
        "conditions": summary["conditions"],
        "paired_diagnostics": pair_reports,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("run_dir", type=Path)
    args = parser.parse_args()
    print(_json(verify(args.run_dir)), end="")


if __name__ == "__main__":
    main()
