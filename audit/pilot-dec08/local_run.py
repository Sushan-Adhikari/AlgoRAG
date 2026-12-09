"""Run a fresh local RAG evaluation through Ollama and retain its evidence."""

import argparse
import fcntl
import hashlib
import http.client
import json
import platform
import re
import subprocess
import sys
from collections import Counter
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from importlib.metadata import version
from pathlib import Path
from random import Random
from statistics import mean, median
from time import monotonic

from backend.rag.embeddings import EmbeddingClient
from backend.rag.generator import Generator
from backend.rag.preprocessing import MathPreprocessor
from backend.rag.retriever import Retriever

from .metrics import corpus_bleu, score_answer_overlap
from .replay import DATASET, ROOT, TOPICS, _atomic_write, question_id


@dataclass(frozen=True)
class Condition:
    retrieval: bool = False
    normalize_query: bool = False
    rerank: bool = False
    few_shot: bool = False


CONDITIONS = {
    "zero-shot": Condition(),
    "few-shot": Condition(few_shot=True),
    "dense": Condition(retrieval=True),
    "dense-normalized": Condition(retrieval=True, normalize_query=True),
    "rerank": Condition(retrieval=True, rerank=True),
    "rerank-normalized": Condition(retrieval=True, normalize_query=True, rerank=True),
    "few-shot-rerank-normalized": Condition(
        retrieval=True, normalize_query=True, rerank=True, few_shot=True,
    ),
}

# Fixed demonstrations written for this diagnostic. Keep them out of the test set.
DEMONSTRATIONS = [
    {"role": "user", "content": "An array has one counter per bucket. What is the cost of adding 1 to just the bucket at a known valid index?"},
    {"role": "assistant", "content": "On a word RAM where each counter fits in a word, the algorithm does one index calculation and one read, increment, and write. This is constant work, so time is Θ(1)."},
    {"role": "user", "content": "Prove that in a rooted tree with exactly 12 leaves there must be at least one leaf at maximum depth."},
    {"role": "assistant", "content": "Choose a vertex at maximum depth, which exists because the tree is finite. If that vertex had a child, the child would be one level deeper, a contradiction. The chosen vertex is therefore a leaf."},
]


def _digest(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _json(data: object) -> str:
    return json.dumps(data, ensure_ascii=False, sort_keys=True, indent=2, allow_nan=False) + "\n"


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _ollama(path: str, timeout: int, payload: dict | None = None) -> dict:
    conn = http.client.HTTPConnection("127.0.0.1", 11434, timeout=timeout)
    try:
        conn.request(
            "POST" if payload is not None else "GET",
            path,
            body=_json(payload).encode("utf-8") if payload is not None else None,
            headers={"Content-Type": "application/json"},
        )
        response = conn.getresponse()
        body = response.read().decode("utf-8")
        if response.status != 200:
            raise RuntimeError(f"Ollama HTTP {response.status}: {body[:500]}")
        result = json.loads(body)
        if not isinstance(result, dict):
            raise ValueError("Expected an Ollama JSON object")
        return result
    finally:
        conn.close()


def _model_receipt(model: str, timeout: int) -> dict:
    models = _ollama("/api/tags", timeout)["models"]
    for receipt in models:
        if receipt["name"] == model:
            if not re.fullmatch(r"[0-9a-f]{64}", receipt["digest"]):
                raise ValueError(f"Missing or invalid model digest for {model}")
            return receipt
    raise ValueError(f"Model must already be installed in local Ollama: {model}")


def _cases(raw: bytes) -> list[dict]:
    rows = json.loads(raw)
    if not isinstance(rows, list) or not rows:
        raise ValueError("Expected a nonempty JSON list of evaluation questions")
    cases = {}
    for position, row in enumerate(rows, 1):
        key = question_id(row["query"])
        topic = row["metadata"]["topic"]
        if topic not in TOPICS or not row["reference_answer"].strip():
            raise ValueError(f"Missing reference or invalid topic at dataset row {position}")
        if key in cases:
            if cases[key]["topic"] != topic:
                raise ValueError(f"Conflicting topic labels at dataset row {position}")
            cases[key]["legacy_rows"].append(position)
        else:
            cases[key] = {
                "question_id": key,
                "query": row["query"],
                "reference": row["reference_answer"],
                "topic": topic,
                "legacy_rows": [position],
            }
    return list(cases.values())


def _status(response: dict) -> str:
    if response.get("done") is not True:
        return "incomplete"
    if response.get("done_reason") == "length":
        return "truncated"
    if response.get("done_reason") != "stop":
        return "unclassified_stop"
    message = response.get("message")
    content = message.get("content") if isinstance(message, dict) else None
    return "completed" if isinstance(content, str) and content.strip() else "empty_response"


def _evaluate(
    case: dict, name: str, retriever, preprocessor: MathPreprocessor,
    request_options: dict, top_k: int, timeout: int,
) -> dict:
    start = monotonic()
    condition = CONDITIONS[name]
    record = {**case, "condition": name, "started_at": _now()}
    query = case["query"]
    features = preprocessor.extract_query_features(query)
    hits = []
    if condition.retrieval:
        retrieval_query = preprocessor.preprocess_for_embedding(query) if condition.normalize_query else query
        record["retrieval_query"] = retrieval_query
        try:
            hits = retriever.retrieve(
                retrieval_query, query_metadata=features, top_k=top_k, rerank=condition.rerank,
            )
        except Exception as exc:
            return {**record, "status": "retrieval_error", "error": str(exc), "wall_seconds": monotonic() - start}
        if not hits:
            return {**record, "status": "no_context", "wall_seconds": monotonic() - start}
    record["retrieved"] = hits
    record["retrieval_seconds"] = monotonic() - start if condition.retrieval else None
    messages = Generator.build_messages(query, hits, features["query_type"], include_retrieval_scores=False)
    messages[-1]["content"] += "\nUse at most 120 words when possible. State the result and justify it.\n"
    if condition.few_shot:
        messages[1:1] = DEMONSTRATIONS
    payload = {**request_options, "messages": messages}
    record["request"] = payload
    record["request_sha256"] = _digest(_json(payload).encode("utf-8"))
    try:
        response = _ollama("/api/chat", timeout, payload)
    except TimeoutError:
        return {**record, "status": "timeout", "wall_seconds": monotonic() - start}
    except (OSError, RuntimeError, http.client.HTTPException, ValueError) as exc:
        return {**record, "status": "generation_error", "error": str(exc), "wall_seconds": monotonic() - start}
    if response.get("model") != payload["model"]:
        return {**record, "response": response, "status": "model_mismatch", "wall_seconds": monotonic() - start}
    record.update(response=response, status=_status(response), wall_seconds=monotonic() - start)
    if record["status"] == "completed":
        record["overlap"] = asdict(score_answer_overlap(
            candidate=response["message"]["content"], reference=case["reference"],
        ))
    return record


def _summary(results: list[dict], planned: int) -> dict:
    completed = [row for row in results if row["status"] == "completed"]
    summary = {
        "planned_distinct_questions": planned,
        "recorded_attempts": len(results),
        "statuses": dict(Counter(row["status"] for row in results)),
        "topic_statuses": {
            topic: dict(Counter(row["status"] for row in results if row["topic"] == topic))
            for topic in sorted({row["topic"] for row in results})
        },
    }
    if completed:
        candidates = [row["response"]["message"]["content"] for row in completed]
        bleu, signature = corpus_bleu(candidates, [row["reference"] for row in completed])
        summary["completed_only_lexical"] = {
            "n": len(completed),
            "corpus_bleu_4": bleu,
            "sacrebleu_signature": signature,
            "mean_rouge_l_f1": mean(row["overlap"]["rouge_l_f1"] for row in completed),
        }
        summary["completed_only_wall_seconds"] = {
            "mean": mean(row["wall_seconds"] for row in completed),
            "median": median(row["wall_seconds"] for row in completed),
        }
    return summary


def _rating_outputs(results: list[dict], seed: int, run_identity: str) -> tuple[str, dict[str, str]]:
    """Create a shuffled answer packet and a separate condition key."""
    blinded = []
    answer_keys = {}
    for row in results:
        if row["status"] != "completed":
            continue
        answer_id = "a-" + _digest(f'{run_identity}|{row["question_id"]}|{row["condition"]}'.encode())
        answer_keys[answer_id] = row["condition"]
        blinded.append({
            "answer_id": answer_id,
            "question_id": row["question_id"],
            "question": row["query"],
            "answer": row["response"]["message"]["content"],
            "correctness": None,
            "clarity": None,
            "notes": None,
        })
    Random(seed).shuffle(blinded)
    return "".join(json.dumps(row, ensure_ascii=False) + "\n" for row in blinded), answer_keys


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--index", required=True, type=Path)
    parser.add_argument("--dataset", type=Path, default=ROOT / DATASET)
    parser.add_argument("--run-dir", required=True, type=Path)
    parser.add_argument("--model", required=True)
    parser.add_argument("--top-k", type=int, default=3)
    parser.add_argument("--max-tokens", type=int, default=384)
    parser.add_argument("--timeout", type=int, default=120)
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--limit", type=int, help="Use one question per topic first, then the remaining dataset order")
    parser.add_argument("--conditions", nargs="+", choices=CONDITIONS, default=list(CONDITIONS))
    parser.add_argument("--resume", action="store_true")
    args = parser.parse_args()
    if min(args.top_k, args.max_tokens, args.timeout) < 1 or (args.limit is not None and args.limit < 1):
        parser.error("Counts, token budget, and timeout must be positive")
    if len(args.conditions) != len(set(args.conditions)):
        parser.error("Each condition must be selected only once")

    dataset_raw = args.dataset.read_bytes()
    cases = _cases(dataset_raw)
    if args.limit is not None:
        first_by_topic = {}
        for case in cases:
            first_by_topic.setdefault(case["topic"], case)
        first = {case["question_id"] for case in first_by_topic.values()}
        cases = [*first_by_topic.values(), *(case for case in cases if case["question_id"] not in first)][:args.limit]

    demonstration_ids = {question_id(row["content"]) for row in DEMONSTRATIONS if row["role"] == "user"}
    if demonstration_ids.intersection(case["question_id"] for case in cases):
        raise ValueError("A few-shot demonstration appears in the test dataset")

    manifest_raw = (args.index / "index_manifest.json").read_bytes()
    index = json.loads(manifest_raw)
    if (
        index["schema_version"] != 1 or index["embedding_backend"] != "local" or index["vector_db"] != "chroma"
        or not re.fullmatch(r"[0-9a-f]{40}", index["embedding_revision"] or "")
    ):
        raise ValueError("Expected a fresh Chroma index with an explicitly pinned local embedding revision")
    model = _model_receipt(args.model, args.timeout)
    options = {
        "model": args.model,
        "stream": False,
        "think": False,
        "keep_alive": "10m",
        "options": {"temperature": 0, "seed": args.seed, "num_ctx": 4096, "num_predict": args.max_tokens},
    }
    manifest = {
        "schema_version": 1,
        "scope": "fresh local diagnostic with unreviewed archived references",
        "dataset_sha256": _digest(dataset_raw),
        "index_manifest_sha256": _digest(manifest_raw),
        "index_manifest": index,
        "model": model,
        "ollama_version": _ollama("/api/version", args.timeout)["version"],
        "request_options": options,
        "top_k": args.top_k,
        "conditions": {name: asdict(CONDITIONS[name]) for name in args.conditions},
        "condition_order": "rotate the supplied condition order by one per question",
        "conditions_in_rotation_order": args.conditions,
        "demonstrations": DEMONSTRATIONS,
        "timeout_seconds": args.timeout,
        "question_ids": [case["question_id"] for case in cases],
        "runtime": {
            "python": platform.python_version(), "platform": platform.platform(),
            **{name: version(name) for name in ("chromadb", "numpy", "sacrebleu", "sentence-transformers", "torch", "transformers")},
        },
        "git_head": subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=ROOT, text=True).strip(),
        "implementation_sha256": {
            str(path.relative_to(ROOT)): _digest(path.read_bytes())
            for path in [
                Path(__file__).resolve(), ROOT / "evaluation/metrics.py",
                *(ROOT / "backend/rag").glob("*.py"),
            ]
        },
    }

    args.run_dir.mkdir(parents=True, exist_ok=args.resume)
    with (args.run_dir / ".lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        manifest_path = args.run_dir / "run_manifest.json"
        if args.resume:
            previous = json.loads(manifest_path.read_text(encoding="utf-8"))
            if previous["settings"] != manifest:
                raise ValueError("Run manifest changed. Start a new run directory.")
        else:
            _atomic_write(manifest_path, _json({"created_at": _now(), "settings": manifest}))

        embedding = EmbeddingClient(
            backend="local", config={"model_name": index["embedding_model"], "revision": index["embedding_revision"]},
            allow_fallback=False,
        )
        if embedding.dimension != index["embedding_dimension"]:
            raise ValueError("Embedding model dimension does not match the index manifest")
        retriever = Retriever(embedding, db_path=str(args.index), collection_name=index["collection"],
                              require_existing=True)
        ids = sorted(retriever.collection.get(include=[])["ids"])
        if len(ids) != index["chunks"] or _digest("\n".join(ids).encode("utf-8")) != index["chunk_ids_sha256"]:
            raise ValueError("Index content IDs do not match the index manifest")

        record_dir = args.run_dir / "items"
        record_dir.mkdir(exist_ok=True)
        preprocessor = MathPreprocessor()
        results = []
        planned = len(cases) * len(args.conditions)
        for case_index, case in enumerate(cases):
            rotation = case_index % len(args.conditions)
            for name in args.conditions[rotation:] + args.conditions[:rotation]:
                path = record_dir / f'{case["question_id"]}.{name}.json'
                if path.exists():
                    record = json.loads(path.read_text(encoding="utf-8"))
                    expected = {**case, "condition": name}
                    if any(record[key] != value for key, value in expected.items()):
                        raise ValueError(f"Stored item changed: {path}")
                else:
                    record = _evaluate(case, name, retriever, preprocessor, options, args.top_k, args.timeout)
                    _atomic_write(path, _json(record))
                results.append(record)
                print(f'{len(results)}/{planned} {case["topic"]} {name}: '
                      f'{record["status"]} ({record["wall_seconds"]:.1f}s)', flush=True)
                if not any(row["status"] == "completed" for row in results) and len(results) >= len(args.conditions) and all(
                    row["status"] in {"generation_error", "retrieval_error", "timeout", "model_mismatch"} for row in results
                ):
                    raise RuntimeError("No request completed in the first batch. Inspect the saved failures.")

        if _model_receipt(args.model, args.timeout)["digest"] != model["digest"]:
            raise ValueError("The installed model digest changed during the run")
        summary = {
            "planned_attempts": planned,
            "recorded_attempts": len(results),
            "conditions": {
                name: _summary([row for row in results if row["condition"] == name], len(cases))
                for name in args.conditions
            },
        }
        _atomic_write(args.run_dir / "summary.json", _json(summary))
        packet, answer_key = _rating_outputs(results, args.seed, _digest(_json(manifest).encode()))
        _atomic_write(args.run_dir / "rating_packet.jsonl", packet)
        _atomic_write(args.run_dir / "condition_key.json", _json(answer_key))
        _atomic_write(args.run_dir / "finished.json", _json({"finished_at": _now()}))
    return 0


if __name__ == "__main__":
    sys.exit(main())
