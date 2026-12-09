"""Confirm which provider served every OpenRouter request, from OpenRouter's own generation records.

    python -m algorag.provenance            # query records not yet checked, then summarize
    python -m algorag.provenance --summary  # summarize the archived records only (no network)

Writes experiments/environment/openrouter_generations.jsonl: one line per response id with the provider
and model OpenRouter reports. Needs OPENROUTER_KEY in .env for the query step; the key is never printed.
"""

from __future__ import annotations

import argparse
import json
import os
import time
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "experiments" / "environment" / "openrouter_generations.jsonl"
SOURCES = [ROOT / "experiments" / "generations" / "mistral.jsonl",
           ROOT / "experiments" / "judgments" / "answers.haiku.jsonl",
           ROOT / "experiments" / "judgments" / "passages.haiku.jsonl"]
URL = "https://openrouter.ai/api/v1/generation"


def response_ids() -> dict[str, str]:
    """response id -> archive file name, for every successful OpenRouter request."""
    ids = {}
    for path in SOURCES:
        if path.exists():
            for line in path.open(encoding="utf-8"):
                rec = json.loads(line)
                if rec.get("status") == "ok" and rec.get("response_id"):
                    ids[rec["response_id"]] = path.name
    return ids


def archived() -> dict[str, dict]:
    if not OUT.exists():
        return {}
    return {r["id"]: r for r in map(json.loads, OUT.open(encoding="utf-8"))}


def fetch(gid: str, key: str) -> dict | None:
    import httpx

    for attempt in range(6):
        try:
            r = httpx.get(URL, params={"id": gid}, headers={"Authorization": f"Bearer {key}"}, timeout=30)
        except httpx.HTTPError:
            r = None
        if r is not None and r.status_code == 200:
            d = r.json().get("data", {})
            return {"id": gid, "provider_name": d.get("provider_name"), "model": d.get("model"),
                    "created_at": d.get("created_at")}
        time.sleep(2 ** attempt)  # records appear with a short delay; 404 and 429 are retried
    return None


def query(workers: int = 4) -> int:
    from .llm import load_dotenv

    load_dotenv(ROOT / ".env")
    key = os.environ.get("OPENROUTER_KEY")
    if not key:
        raise SystemExit("OPENROUTER_KEY is not set")
    todo = [g for g in response_ids() if g not in archived()]
    missing = 0
    OUT.parent.mkdir(parents=True, exist_ok=True)
    with ThreadPoolExecutor(workers) as pool, OUT.open("a", encoding="utf-8") as fh:
        for rec in pool.map(lambda g: fetch(g, key), todo):
            if rec is None:
                missing += 1
            else:
                fh.write(json.dumps(rec, sort_keys=True) + "\n")
                fh.flush()
    return missing


def summary() -> dict:
    ids, recs = response_ids(), archived()
    out = {}
    for name in sorted(set(ids.values())):
        mine = [recs[g] for g, src in ids.items() if src == name and g in recs]
        out[name] = {"requests": sum(src == name for src in ids.values()), "checked": len(mine),
                     "providers": dict(Counter(r["provider_name"] for r in mine)),
                     "models": dict(Counter(r["model"] for r in mine))}
    return out


def main(argv: list[str] | None = None) -> None:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--summary", action="store_true", help="no network: summarize the archived records")
    ap.add_argument("--workers", type=int, default=4)
    args = ap.parse_args(argv)
    if not args.summary:
        missing = query(args.workers)
        if missing:
            print(f"{missing} records could not be fetched yet; run again later")
    print(json.dumps(summary(), indent=2))


if __name__ == "__main__":
    main()
