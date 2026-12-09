"""AlgoRAG experiment pipeline.

    python -m algorag.pipeline questions        # dataset -> questions.jsonl (dedup, keep all references)
    python -m algorag.pipeline corpus           # fetch + verify + extract + chunk the open corpus
    python -m algorag.pipeline index            # dense embeddings (raw and math-normalized)
    python -m algorag.pipeline retrieve         # every retriever for every question -> retrieval.jsonl
    python -m algorag.pipeline generate --generator deepseek
    python -m algorag.pipeline judge-answers --judge <name>
    python -m algorag.pipeline judge-passages --judge <name>

Each stage reads only committed inputs and earlier stages' outputs, records SHA-256 digests of
what it consumed, and refuses to overwrite outputs built from different inputs.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
import unicodedata
from concurrent.futures import ThreadPoolExecutor, as_completed
from importlib.metadata import version
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
EXP = ROOT / "experiments"
CONFIG_PATH = EXP / "config.json"
TOPICS = ("asymptotic_analysis", "recurrence_relations", "dynamic_programming", "graph_algorithms",
          "np_completeness", "sorting_algorithms", "divide_and_conquer")


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def sha256_path(path: Path) -> str:
    return sha256_bytes(path.read_bytes())


def write_json(path: Path, data) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    tmp.replace(path)


def write_jsonl(path: Path, rows: list[dict]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text("".join(json.dumps(r, ensure_ascii=False, sort_keys=True) + "\n" for r in rows), encoding="utf-8")
    tmp.replace(path)


def read_jsonl(path: Path) -> list[dict]:
    with path.open(encoding="utf-8") as handle:
        return [json.loads(line) for line in handle if line.strip()]


def config() -> dict:
    return json.loads(CONFIG_PATH.read_text(encoding="utf-8"))


def question_id(question: str) -> str:
    """Same identity rule as the V1 replay (evaluation/replay.py): NFC + collapsed whitespace."""
    normalized = " ".join(unicodedata.normalize("NFC", question).split())
    return "q-" + sha256_bytes(normalized.encode("utf-8"))


# ---------------------------------------------------------------------------------------------
def stage_questions(_args) -> None:
    cfg = config()
    raw = (ROOT / cfg["dataset"]["path"]).read_bytes()
    rows = json.loads(raw)
    merged: dict[str, dict] = {}
    for position, row in enumerate(rows, 1):
        qid = question_id(row["query"])
        meta = row["metadata"]
        if meta["topic"] not in TOPICS:
            raise ValueError(f"Unknown topic at row {position}")
        if qid not in merged:
            merged[qid] = {"question_id": qid, "question": " ".join(row["query"].split()),
                           "topic": meta["topic"], "difficulty": meta.get("difficulty"),
                           "query_type": meta.get("query_type"), "stated_source": meta.get("source"),
                           "references": [], "v1_rows": []}
        entry = merged[qid]
        if entry["topic"] != meta["topic"]:
            raise ValueError(f"Conflicting topic for duplicate question at row {position}")
        if row["reference_answer"].strip() not in entry["references"]:
            entry["references"].append(row["reference_answer"].strip())
        entry["v1_rows"].append(position)
    questions = sorted(merged.values(), key=lambda q: q["v1_rows"][0])
    write_jsonl(EXP / "questions.jsonl", questions)
    write_json(EXP / "questions_manifest.json", {
        "dataset_path": cfg["dataset"]["path"], "dataset_sha256": sha256_bytes(raw),
        "rows": len(rows), "distinct_questions": len(questions),
        "questions_jsonl_sha256": sha256_path(EXP / "questions.jsonl"),
    })
    print(f"{len(rows)} rows -> {len(questions)} distinct questions")


def stage_corpus(_args) -> None:
    from . import corpus

    cfg = config()["corpus"]
    chunks, manifest = corpus.build(ROOT / "data" / "open_corpus", cfg["chunk_size_words"], cfg["chunk_overlap_words"])
    write_jsonl(EXP / "corpus" / "chunks.jsonl", chunks)
    manifest["pymupdf_version"] = version("pymupdf")
    if sha256_path(EXP / "corpus" / "chunks.jsonl") != manifest["chunks_jsonl_sha256"]:
        raise AssertionError("chunks.jsonl digest mismatch after write")
    write_json(EXP / "corpus" / "manifest.json", manifest)
    print(f"{manifest['n_chunks']} chunks; sha256 {manifest['chunks_jsonl_sha256']}")


def load_chunks() -> list[dict]:
    path = EXP / "corpus" / "chunks.jsonl"
    manifest = json.loads((EXP / "corpus" / "manifest.json").read_text())
    if sha256_path(path) != manifest["chunks_jsonl_sha256"]:
        raise ValueError("corpus/chunks.jsonl does not match corpus/manifest.json")
    return read_jsonl(path)


def stage_index(_args) -> None:
    from .embed import Encoder
    from .mathnorm import normalize

    cfg = config()["embedding"]
    chunks = load_chunks()
    encoder = Encoder(cfg["model"], cfg["revision"], cfg["batch_size"])
    out = EXP / "index"
    out.mkdir(parents=True, exist_ok=True)
    digests = {}
    for name, texts in (("dense_raw", [c["text"] for c in chunks]),
                        ("dense_math", [normalize(c["text"]) for c in chunks])):
        matrix = encoder(texts)
        np.save(out / f"{name}.npy", matrix)
        digests[name] = sha256_path(out / f"{name}.npy")
        print(name, matrix.shape)
    write_json(out / "index_manifest.json", {
        "embedding_model": cfg["model"], "embedding_revision": cfg["revision"],
        "dimension": encoder.dimension, "n_chunks": len(chunks),
        "chunks_jsonl_sha256": sha256_path(EXP / "corpus" / "chunks.jsonl"),
        "matrix_sha256": digests,
        "versions": {p: version(p) for p in ("torch", "sentence-transformers", "transformers", "numpy")},
    })


def stage_retrieve(_args) -> None:
    from .embed import Encoder
    from .retrieval import PedagogyWeights, RetrievalSuite

    cfg = config()
    chunks = load_chunks()
    index_manifest = json.loads((EXP / "index" / "index_manifest.json").read_text())
    if index_manifest["chunks_jsonl_sha256"] != sha256_path(EXP / "corpus" / "chunks.jsonl"):
        raise ValueError("Index was built from a different corpus; rerun the index stage")
    encoder = Encoder(cfg["embedding"]["model"], cfg["embedding"]["revision"], cfg["embedding"]["batch_size"])
    r = cfg["retrieval"]
    suite = RetrievalSuite(
        chunks, np.load(EXP / "index" / "dense_raw.npy"), np.load(EXP / "index" / "dense_math.npy"), encoder,
        depth=r["candidate_depth"], rrf_k=r["rrf_k"], rerank_pool=r["rerank_pool"],
        weights=PedagogyWeights(blend=r["pedagogy_blend"]), seed=r["random_seed"],
    )
    rows = []
    for q in read_jsonl(EXP / "questions.jsonl"):
        rows.append({"question_id": q["question_id"], "results": suite.run(q["question_id"], q["question"], r["k"])})
    write_jsonl(EXP / "retrieval.jsonl", rows)
    write_json(EXP / "retrieval_manifest.json", {
        "questions_jsonl_sha256": sha256_path(EXP / "questions.jsonl"),
        "chunks_jsonl_sha256": sha256_path(EXP / "corpus" / "chunks.jsonl"),
        "index_manifest_sha256": sha256_path(EXP / "index" / "index_manifest.json"),
        "retrieval_config": r, "retrieval_jsonl_sha256": sha256_path(EXP / "retrieval.jsonl"),
    })
    print(f"retrieval for {len(rows)} questions")


# ---------------------------------------------------------------------------------------------
def _parallel(tasks, workers: int, label: str) -> list[dict]:
    """Run tasks; stop early (and say so) when a provider reports an exhausted balance or quota."""
    from .llm import quota_exhausted

    results, done, failures = [], 0, 0
    pool = ThreadPoolExecutor(max_workers=workers)
    futures = [pool.submit(task) for task in tasks]
    try:
        for future in as_completed(futures):
            record = future.result()
            results.append(record)
            done += 1
            failures += record["status"] != "ok"
            if record["status"] != "ok" and quota_exhausted(record.get("error")):
                pending = sum(not f.done() for f in futures)
                print(f"{label}: QUOTA EXHAUSTED after {done} requests ({pending} not sent): "
                      f"{record['error'][:160]}", flush=True)
                for f in futures:
                    f.cancel()
                print(f"{label}: {done}/{len(futures)} done, {failures + pending} failed", flush=True)
                break
            if done % 25 == 0 or done == len(futures):
                print(f"{label}: {done}/{len(futures)} done, {failures} failed", flush=True)
    finally:
        pool.shutdown(wait=True, cancel_futures=True)
    return results


# ---------------------------------------------------------------------------------------------
# Expected requests. Generation, judging and analysis all derive the request for every cell from
# the current config, questions and retrieval, and accept only a cached record whose request hash
# matches. A record made from an older corpus, retrieval, prompt or setting is therefore never used.
def all_conditions(generator: str) -> list[str]:
    spec = config()["generation"]["generators"][generator]
    return spec["conditions"] + spec.get("extended_conditions", [])


def generator_client(generator: str, require_key: bool = True):
    from .llm import ChatClient, load_dotenv

    load_dotenv(ROOT / ".env")
    spec = config()["generation"]["generators"][generator]
    extra = {"options": {"num_ctx": spec["num_ctx"]}} if spec["provider"] == "ollama" else spec.get("extra")
    return ChatClient(spec["provider"], spec["model"], spec.get("base_url"), spec.get("api_key_env"),
                      extra=extra, require_key=require_key)


def generation_requests(client, generator: str, conditions=None, limit=None) -> dict[tuple, tuple[dict, dict]]:
    """(question_id, condition) -> (request body, meta), in question-major order."""
    from .prompts import generation_messages

    gen_cfg = config()["generation"]
    conditions = conditions or all_conditions(generator)
    unknown = set(conditions) - set(all_conditions(generator))
    if unknown:
        raise ValueError(f"Conditions not configured for {generator}: {sorted(unknown)}")
    chunks = {c["chunk_id"]: c for c in load_chunks()}
    retrieval = {row["question_id"]: row["results"] for row in read_jsonl(EXP / "retrieval.jsonl")}
    questions = read_jsonl(EXP / "questions.jsonl")[: limit or None]
    out = {}
    for q in questions:
        for name in conditions:
            cond = gen_cfg["conditions"][name]
            passages = None
            if cond["retriever"]:
                passages = [chunks[hit["chunk_id"]] for hit in retrieval[q["question_id"]][cond["retriever"]]]
            body = client.request_body(generation_messages(q["question"], passages, cond["few_shot"]),
                                       gen_cfg["temperature"], gen_cfg["max_output_tokens"], gen_cfg["seed"])
            meta = {"question_id": q["question_id"], "condition": name, "generator": generator,
                    "chunk_ids": [p["chunk_id"] for p in passages] if passages else []}
            out[(q["question_id"], name)] = (body, meta)
    return out


def select_current(path: Path, expected: dict) -> dict:
    """Keep, for each expected cell, the successful cached record whose request hash matches."""
    from .llm import Cache, request_key

    cache = Cache(path)
    out = {}
    for cell, (body, _meta) in expected.items():
        record = cache.get(request_key(body))
        if record is not None:
            out[cell] = record
    return out


def current_generations(generator: str) -> dict[tuple, dict]:
    client = generator_client(generator, require_key=False)
    return select_current(EXP / "generations" / f"{generator}.jsonl", generation_requests(client, generator))


def stage_generate(args) -> None:
    from .llm import Cache, cached_call

    spec = config()["generation"]["generators"][args.generator]
    client = generator_client(args.generator)
    cache = Cache(EXP / "generations" / f"{args.generator}.jsonl")
    expected = generation_requests(client, args.generator, args.conditions, args.limit)
    if args.conditions:  # run condition-major so that earlier conditions complete first
        order = {c: i for i, c in enumerate(args.conditions)}
        cells = sorted(expected, key=lambda cell: order[cell[1]])
    else:
        cells = list(expected)
    tasks = [lambda body=expected[c][0], meta=expected[c][1]: cached_call(client, cache, body, meta) for c in cells]
    workers = 1 if spec["provider"] == "ollama" else args.workers
    _parallel(tasks, workers, f"generate {args.generator}")


def judge_client(name: str, require_key: bool = True):
    from .llm import ChatClient, load_dotenv

    load_dotenv(ROOT / ".env")
    spec = config()["judging"]["judges"][name]
    return ChatClient(spec["provider"], spec["model"], spec.get("base_url"), spec.get("api_key_env"),
                      extra=spec.get("extra"), require_key=require_key), spec


LABELS = [chr(ord("A") + i) for i in range(26)]


def judgeable_generators(judge: str) -> list[str]:
    """Generators whose answers a judge may grade: never its own model family (self-preference)."""
    cfg = config()
    family = cfg["judging"]["judges"][judge]["family"]
    return [g for g, spec in cfg["generation"]["generators"].items() if spec["family"] != family]


def answer_judge_requests(client, spec, judge: str, generators, limit=None) -> dict[tuple, tuple[dict, dict]]:
    """(generator, question_id) -> (request, meta). One request holds every condition's answer to the
    question, blinded and shuffled; it is built only when all of the generator's conditions are present,
    so every condition is graded in the same context."""
    from random import Random

    from .prompts import answer_judge_messages

    questions = read_jsonl(EXP / "questions.jsonl")[: limit or None]
    gens = config()["generation"]["generators"]
    for generator in generators:
        if gens[generator]["family"] == spec["family"]:
            raise ValueError(f"judge {judge} ({spec['family']}) must not grade its own family's answers ({generator})")
    out = {}
    for generator in generators:
        conditions = all_conditions(generator)
        records = current_generations(generator)
        for q in questions:
            qid = q["question_id"]
            if any((qid, c) not in records for c in conditions):
                continue
            items = [(c, records[(qid, c)]) for c in conditions]
            salt = spec.get("shuffle_salt")
            Random(f"answers|{generator}|{qid}" + (f"|{salt}" if salt else "")).shuffle(items)
            labelled = [(LABELS[i], record["response_text"]) for i, (_, record) in enumerate(items)]
            body = client.request_body(answer_judge_messages(q["question"], q["references"], labelled),
                                       config()["judging"]["temperature"], spec["max_tokens"], None,
                                       json_mode=spec.get("json_mode", True))
            meta = {"question_id": qid, "generator": generator, "judge": judge,
                    "labels": {LABELS[i]: {"condition": c, "generation_key": r["key"]} for i, (c, r) in enumerate(items)}}
            out[(generator, qid)] = (body, meta)
    return out


def current_answer_judgments(judge: str, generators=None) -> dict[tuple, dict]:
    client, spec = judge_client(judge, require_key=False)
    generators = generators or judgeable_generators(judge)
    return select_current(EXP / "judgments" / f"answers.{judge}.jsonl",
                          answer_judge_requests(client, spec, judge, generators))


def stage_judge_answers(args) -> None:
    from .llm import Cache, cached_call

    client, spec = judge_client(args.judge)
    cache = Cache(EXP / "judgments" / f"answers.{args.judge}.jsonl")
    if not args.generators:
        args.generators = judgeable_generators(args.judge)
    expected = answer_judge_requests(client, spec, args.judge, args.generators, args.limit)
    if args.sample:
        from random import Random
        cells = sorted(expected)
        expected = {c: expected[c] for c in Random(args.sample_seed).sample(cells, min(args.sample, len(cells)))}
    tasks = [lambda body=b, meta=m: cached_call(client, cache, body, meta) for b, m in expected.values()]
    _parallel(tasks, args.workers, f"judge answers {args.judge}")


PASSAGE_RETRIEVERS = ["random", "bm25", "bm25_math", "dense", "dense_math", "hybrid", "hybrid_math", "algorag"]


def passage_judge_requests(client, spec, judge: str, retrievers=None, limit=None) -> dict[str, tuple[dict, dict]]:
    """question_id -> (request, meta): the pooled top-k passages of all compared retrievers, shuffled."""
    from random import Random

    from .prompts import passage_judge_messages

    retrievers = retrievers or PASSAGE_RETRIEVERS
    chunks = {c["chunk_id"]: c for c in load_chunks()}
    questions = {q["question_id"]: q for q in read_jsonl(EXP / "questions.jsonl")}
    out = {}
    for row in read_jsonl(EXP / "retrieval.jsonl")[: limit or None]:
        pooled = sorted({hit["chunk_id"] for name in retrievers for hit in row["results"][name]})
        salt = spec.get("shuffle_salt")
        Random(f"passages|{row['question_id']}" + (f"|{salt}" if salt else "")).shuffle(pooled)
        labelled = [(f"P{i + 1}", chunks[cid]["text"]) for i, cid in enumerate(pooled)]
        body = client.request_body(passage_judge_messages(questions[row["question_id"]]["question"], labelled),
                                   config()["judging"]["temperature"], spec["max_tokens"], None,
                                   json_mode=spec.get("json_mode", True))
        meta = {"question_id": row["question_id"], "judge": judge,
                "labels": {f"P{i + 1}": cid for i, cid in enumerate(pooled)}}
        out[row["question_id"]] = (body, meta)
    return out


def current_passage_judgments(judge: str) -> dict[str, dict]:
    client, spec = judge_client(judge, require_key=False)
    return select_current(EXP / "judgments" / f"passages.{judge}.jsonl", passage_judge_requests(client, spec, judge))


def stage_judge_passages(args) -> None:
    from .llm import Cache, cached_call

    client, spec = judge_client(args.judge)
    cache = Cache(EXP / "judgments" / f"passages.{args.judge}.jsonl")
    expected = passage_judge_requests(client, spec, args.judge, args.retrievers, args.limit)
    if args.sample:
        from random import Random
        cells = sorted(expected)
        expected = {c: expected[c] for c in Random(args.sample_seed).sample(cells, min(args.sample, len(cells)))}
    tasks = [lambda body=b, meta=m: cached_call(client, cache, body, meta) for b, m in expected.values()]
    _parallel(tasks, args.workers, f"judge passages {args.judge}")


def stage_status(args) -> None:
    """Print how many expected requests have a current, successful record (for each stage)."""
    cfg = config()
    report = {}
    for g in cfg["generation"]["generators"]:
        expected = generation_requests(generator_client(g, require_key=False), g)
        report[f"generate {g}"] = (len(current_generations(g)), len(expected))
    for j in cfg["judging"]["judges"]:
        client, spec = judge_client(j, require_key=False)
        report[f"judge-passages {j}"] = (len(current_passage_judgments(j)), len(passage_judge_requests(client, spec, j)))
        expected = answer_judge_requests(client, spec, j, judgeable_generators(j))
        report[f"judge-answers {j}"] = (len(current_answer_judgments(j)), len(expected))
    for name, (done, total) in report.items():
        print(f"{name:28s} {done:5d} / {total:5d}")


def stage_environment(args) -> None:
    """Snapshot software, hardware and local-model identity (run before and after generation)."""
    import platform
    import subprocess

    import httpx

    snapshot = {
        "python": platform.python_version(), "platform": platform.platform(), "machine": platform.machine(),
        "packages": sorted(subprocess.check_output([sys.executable, "-m", "pip", "freeze"], text=True).split()),
        "git_head": subprocess.run(["git", "rev-parse", "HEAD"], cwd=ROOT, capture_output=True, text=True).stdout.strip(),
        "config_sha256": sha256_path(CONFIG_PATH),
    }
    try:
        tags = httpx.get("http://127.0.0.1:11434/api/tags", timeout=10).json()["models"]
        snapshot["ollama_version"] = httpx.get("http://127.0.0.1:11434/api/version", timeout=10).json()["version"]
        snapshot["ollama_models"] = {m["name"]: {"digest": m["digest"], "size": m["size"],
                                                 "details": m.get("details")} for m in tags}
    except httpx.HTTPError as exc:
        snapshot["ollama_error"] = str(exc)
    write_json(EXP / "environment" / f"{args.tag}.json", snapshot)
    print(f"wrote environment/{args.tag}.json")


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="stage", required=True)
    for name in ("questions", "corpus", "index", "retrieve"):
        sub.add_parser(name)
    gen = sub.add_parser("generate")
    gen.add_argument("--generator", required=True)
    gen.add_argument("--conditions", nargs="+")
    gen.add_argument("--limit", type=int)
    gen.add_argument("--workers", type=int, default=8)
    ja = sub.add_parser("judge-answers")
    ja.add_argument("--judge", required=True)
    ja.add_argument("--generators", nargs="+",
                    help="default: every generator from a family other than the judge's")
    ja.add_argument("--workers", type=int, default=4)
    ja.add_argument("--limit", type=int)
    ja.add_argument("--sample", type=int, help="grade a seeded random subset of (generator, question) batches")
    ja.add_argument("--sample-seed", type=int, default=13)
    jp = sub.add_parser("judge-passages")
    jp.add_argument("--judge", required=True)
    jp.add_argument("--retrievers", nargs="+", default=None,
                    help="override the pool (default: PASSAGE_RETRIEVERS; the analysis uses only the default)")
    jp.add_argument("--workers", type=int, default=4)
    jp.add_argument("--limit", type=int)
    jp.add_argument("--sample", type=int, help="judge a seeded random subset of questions")
    jp.add_argument("--sample-seed", type=int, default=17)
    sub.add_parser("status")
    env = sub.add_parser("environment")
    env.add_argument("--tag", required=True)
    args = parser.parse_args(argv)
    {"questions": stage_questions, "corpus": stage_corpus, "index": stage_index, "retrieve": stage_retrieve,
     "generate": stage_generate, "judge-answers": stage_judge_answers,
     "judge-passages": stage_judge_passages, "environment": stage_environment, "status": stage_status}[args.stage](args)
    return 0


if __name__ == "__main__":
    sys.exit(main())
