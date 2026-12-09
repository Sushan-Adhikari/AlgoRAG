"""Minimal chat clients with a content-addressed, append-only response cache.

Every request is serialized canonically and hashed; the hash keys a JSONL cache, so a rerun
never repeats a completed call and a changed request can never be confused with an old one.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import threading
import time
from datetime import datetime, timezone
from pathlib import Path

import httpx


def canonical(data) -> str:
    return json.dumps(data, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def request_key(request: dict) -> str:
    return hashlib.sha256(canonical(request).encode("utf-8")).hexdigest()


class Cache:
    """Append-only JSONL store keyed by request hash. Safe for concurrent writers in-process."""

    def __init__(self, path: Path):
        self.path = path
        self.lock = threading.Lock()
        self.records: dict[str, dict] = {}
        if path.exists():
            with path.open(encoding="utf-8") as handle:
                for line in handle:
                    if line.strip():
                        record = json.loads(line)
                        if record.get("status") == "ok":
                            self.records[record["key"]] = record

    def get(self, key: str) -> dict | None:
        return self.records.get(key)

    def put(self, record: dict) -> None:
        with self.lock:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            with self.path.open("a", encoding="utf-8") as handle:
                handle.write(json.dumps(record, ensure_ascii=False, sort_keys=True) + "\n")
            if record.get("status") == "ok":
                self.records[record["key"]] = record


def load_dotenv(path: Path) -> None:
    """Read KEY=VALUE lines into os.environ without printing or logging any value."""
    if not path.exists():
        return
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if line and not line.startswith("#") and "=" in line:
            key, value = line.split("=", 1)
            value = value.strip()
            if value[:1] in ('"', "'") and value.count(value[0]) >= 2:
                value = value[1:value.index(value[0], 1)]  # quoted: take it literally
            else:
                value = re.split(r"(?:^|\s+)#", value, maxsplit=1)[0].strip()  # unquoted: drop an inline comment
            if value and key.strip() not in os.environ:
                os.environ[key.strip()] = value


class ChatClient:
    """provider: 'openai_compatible' (DeepSeek, OpenAI, Gemini's OpenAI endpoint) or 'ollama'."""

    def __init__(self, provider: str, model: str, base_url: str | None = None,
                 api_key_env: str | None = None, extra: dict | None = None, timeout: float = 300,
                 require_key: bool = True):
        self.provider, self.model = provider, model
        self.base_url = (base_url or "http://127.0.0.1:11434").rstrip("/")
        self.api_key = os.environ.get(api_key_env, "") if api_key_env else ""
        if api_key_env and not self.api_key and require_key:
            raise RuntimeError(f"{api_key_env} is not set (put it in .env)")
        self.extra = extra or {}
        self.http = httpx.Client(timeout=timeout)
        # Optional pacing for rate-limited (free-tier) endpoints: at most one request start per interval.
        self.min_interval = float(self.extra.get("min_interval_seconds", 0))
        self._pace_lock = threading.Lock()
        self._next_slot = 0.0

    def _pace(self) -> None:
        if self.min_interval <= 0:
            return
        with self._pace_lock:
            now = time.monotonic()
            wait = self._next_slot - now
            self._next_slot = max(now, self._next_slot) + self.min_interval
        if wait > 0:
            time.sleep(wait)

    def request_body(self, messages: list[dict], temperature: float, max_tokens: int,
                     seed: int | None = None, json_mode: bool = False) -> dict:
        if self.provider == "ollama":
            options = {"temperature": temperature, "num_predict": max_tokens, **self.extra.get("options", {})}
            if seed is not None:
                options["seed"] = seed
            body = {"model": self.model, "messages": messages, "stream": False, "think": False, "options": options}
            if json_mode:
                body["format"] = "json"
            return body
        body = {"model": self.model, "messages": messages, **self.extra.get("body", {})}
        if temperature is not None and not self.extra.get("omit_temperature"):
            body["temperature"] = temperature
        body[self.extra.get("max_tokens_field", "max_tokens")] = max_tokens
        if seed is not None and not self.extra.get("omit_seed"):
            body["seed"] = seed
        if json_mode:
            body["response_format"] = {"type": "json_object"}
        return body

    def send(self, body: dict) -> dict:
        """POST once. Returns {'text', 'finish_reason', 'usage', 'model', 'raw'}; raises on failure."""
        self._pace()
        if self.provider == "ollama":
            response = self.http.post(f"{self.base_url}/api/chat", json=body)
            response.raise_for_status()
            raw = response.json()
            finish = {"stop": "stop", "length": "length"}.get(raw.get("done_reason"), raw.get("done_reason"))
            return {"text": raw["message"]["content"], "finish_reason": finish, "model": raw.get("model"),
                    "usage": {"prompt_tokens": raw.get("prompt_eval_count"), "completion_tokens": raw.get("eval_count")},
                    "raw": raw}
        response = self.http.post(f"{self.base_url}/chat/completions", json=body,
                                  headers={"Authorization": f"Bearer {self.api_key}"})
        if response.status_code >= 400:
            raise RuntimeError(f"HTTP {response.status_code}: {response.text[:400]}")
        raw = response.json()
        choice = raw["choices"][0]
        return {"text": choice["message"].get("content") or "", "finish_reason": choice.get("finish_reason"),
                "model": raw.get("model"), "usage": raw.get("usage"), "raw": raw}


# Errors that retrying cannot fix: an exhausted balance, spending cap or daily quota.
QUOTA_EXHAUSTED = ("insufficient_quota", "Insufficient Balance", "HTTP 402", "PerDay")


def quota_exhausted(error: str | None) -> bool:
    return bool(error) and any(marker in error for marker in QUOTA_EXHAUSTED)


def cached_call(client: ChatClient, cache: Cache, body: dict, meta: dict, retries: int = 4) -> dict:
    key = request_key(body)
    hit = cache.get(key)
    if hit is not None:
        return hit
    error = None
    for attempt in range(retries):
        started = time.monotonic()
        try:
            result = client.send(body)
            record = {
                "key": key, "status": "ok", "meta": meta, "request": body,
                "response_text": result["text"], "finish_reason": result["finish_reason"],
                "response_model": result["model"], "usage": result["usage"],
                "response_id": result["raw"].get("id") or result["raw"].get("created_at"),
                "system_fingerprint": result["raw"].get("system_fingerprint"),
                "latency_seconds": round(time.monotonic() - started, 3),
                "completed_at": datetime.now(timezone.utc).isoformat(),
            }
            cache.put(record)
            return record
        except Exception as exc:  # recorded, then retried with backoff
            error = f"{type(exc).__name__}: {exc}"
            error = error if len(error) <= 1200 else error[:600] + " ... " + error[-600:]
            cache.put({"key": key, "status": "error", "meta": meta, "error": error, "attempt": attempt,
                       "completed_at": datetime.now(timezone.utc).isoformat()})
            if quota_exhausted(error):
                break
            time.sleep(min(120, 2 ** attempt * 5) if "429" in error or "503" in error else min(60, 2 ** attempt * 3))
    return {"key": key, "status": "error", "meta": meta, "error": error}
