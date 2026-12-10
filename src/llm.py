"""Minimal Gemini client (REST) with function calling, usage capture and retries.

No SDK on purpose: the raw request/response is what gets recorded on the
`gen_ai.chat` span, so the trace is the ground truth for the audit.
"""
from __future__ import annotations

import json
import random
import threading
import time
import urllib.error
import urllib.request

from . import config

ENDPOINT = "https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"


class LLMError(RuntimeError):
    pass


# Free tier allows 15 requests per minute; keep a global floor between calls so
# a batch never trips the quota (and never silently retries into a 429 storm).
MIN_INTERVAL_S = 6.5
_rate_lock = threading.Lock()
_last_call = [0.0]


def _pace() -> None:
    with _rate_lock:
        now = time.time()
        wait = MIN_INTERVAL_S - (now - _last_call[0])
        if wait > 0:
            time.sleep(wait)
        _last_call[0] = time.time()


def _post(url: str, body: dict, key: str, timeout: int = 90) -> dict:
    req = urllib.request.Request(
        url,
        data=json.dumps(body).encode("utf-8"),
        headers={"x-goog-api-key": key, "Content-Type": "application/json"},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=timeout) as res:
        return json.loads(res.read().decode("utf-8"))


def generate(contents: list, tools: list | None, system_instruction: str | None,
             temperature: float = config.TEMPERATURE, max_tokens: int = 2048) -> dict:
    """One model call. Returns text, function calls, usage and timing."""
    body: dict = {
        "contents": contents,
        "generationConfig": {"temperature": temperature, "maxOutputTokens": max_tokens},
    }
    if tools:
        body["tools"] = [{"functionDeclarations": tools}]
    if system_instruction:
        body["systemInstruction"] = {"parts": [{"text": system_instruction}]}

    url = ENDPOINT.format(model=config.MODEL)
    key = config.api_key()

    attempts = 0
    last_error: str | None = None
    while attempts < 6:
        attempts += 1
        _pace()
        started = time.time()
        try:
            data = _post(url, body, key)
            latency = time.time() - started
            break
        except urllib.error.HTTPError as exc:
            detail = exc.read().decode("utf-8", "replace")[:400]
            last_error = f"HTTP {exc.code}: {detail}"
            if exc.code in (429, 500, 502, 503, 504) and attempts < 6:
                time.sleep(min(45, 6 * attempts + random.random() * 3))
                continue
            raise LLMError(last_error) from None
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            last_error = f"{type(exc).__name__}: {exc}"
            if attempts < 6:
                time.sleep(min(45, 6 * attempts + random.random() * 3))
                continue
            raise LLMError(last_error) from None

    candidate = (data.get("candidates") or [{}])[0]
    parts = ((candidate.get("content") or {}).get("parts") or [])
    text_parts, calls = [], []
    for part in parts:
        if "text" in part:
            text_parts.append(part["text"])
        if "functionCall" in part:
            fc = part["functionCall"]
            calls.append({"name": fc.get("name"), "args": fc.get("args") or {}, "id": fc.get("id")})
    usage = data.get("usageMetadata") or {}
    return {
        "text": "".join(text_parts).strip(),
        "function_calls": calls,
        "usage": {
            "input": usage.get("promptTokenCount", 0),
            "output": usage.get("candidatesTokenCount", 0),
            "total": usage.get("totalTokenCount", 0),
            "thoughts": usage.get("thoughtsTokenCount", 0),
            "cached": usage.get("cachedContentTokenCount", 0),
        },
        "model": data.get("modelVersion") or config.MODEL,
        "finish_reason": candidate.get("finishReason"),
        "latency_s": round(latency, 3),
        "retries": attempts - 1,
        "raw_parts": parts,
    }
