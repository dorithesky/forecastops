"""Tools the forecasting agent can call.

The market tool wraps the production odds fetcher that lives in the
`metaculus-bot` repository (`odds_fetcher.fetch_market_prob` / `usable`). That
module already computes a confidence score and a gate; the interesting part of
this project is what the *agent path* does with it.

Two tool contracts are provided:

  market_odds_v1  – returns only the blended probability, exactly what a small
                    addition to the deterministic engine needs. It drops
                    `confidence`, so the caller's guardrail (`usable()`) never
                    runs.
  market_odds_v2  – returns a typed envelope: per-provider sources with their
                    match scores, the aggregate confidence, and an explicit
                    status (`ok` / `weak_match` / `no_market` / `error`).
"""
from __future__ import annotations

import json
import os
import sys
import urllib.error
import urllib.request
from pathlib import Path

from . import tracing, verifier

METACULUS_DIR = Path(os.environ.get("METACULUS_BOT_DIR", "/workspace/metaculus-bot"))
if str(METACULUS_DIR) not in sys.path:
    sys.path.insert(0, str(METACULUS_DIR))

import odds_fetcher  # noqa: E402  (production module from metaculus-bot)

METACULUS_API = "https://www.metaculus.com/api/"
UA = "pickle-scout-forecast-agent/0.2 (read-only research)"

# Below this the production engine refuses to use the market signal.
CONFIDENCE_GATE = 0.5
MIN_MATCH = 0.6


# ----------------------------------------------------------------- schemas
TOOL_SCHEMAS = {
    "get_question_details": {
        "name": "get_question_details",
        "description": (
            "Fetch the full description and resolution criteria of the Metaculus question, "
            "plus its scheduled close time. Use this before deciding what the question "
            "actually resolves on."
        ),
        "parameters": {
            "type": "OBJECT",
            "properties": {
                "post_id": {"type": "INTEGER", "description": "Metaculus post id"},
            },
            "required": ["post_id"],
        },
    },
    "search_market_odds": {
        "name": "search_market_odds",
        "description": (
            "Search prediction markets (Polymarket, Manifold, Kalshi) for this question. "
            "Candidates are checked against this exact question first; only markets that ask "
            "the same question are returned as evidence."
        ),
        "parameters": {
            "type": "OBJECT",
            "properties": {
                "question": {
                    "type": "STRING",
                    "description": "The question text to search markets for, in English",
                },
            },
            "required": ["question"],
        },
    },
    "record_forecast": {
        "name": "record_forecast",
        "description": (
            "Record the final forecast. Call this exactly once, when you are done. "
            "`evidence` must list only numbers that came back from a tool in this run."
        ),
        "parameters": {
            "type": "OBJECT",
            "properties": {
                "probability_yes": {"type": "NUMBER", "description": "0.001 to 0.999"},
                "rationale": {"type": "STRING", "description": "2-4 sentences, user-visible"},
                "evidence": {
                    "type": "ARRAY",
                    "items": {"type": "STRING"},
                    "description": "Short citations of the tool results you relied on",
                },
            },
            "required": ["probability_yes", "rationale", "evidence"],
        },
    },
}


# ----------------------------------------------------------------- helpers
def _get_json(url: str, timeout: int = 20) -> dict:
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as res:
        return json.loads(res.read().decode("utf-8", "replace"))


# ----------------------------------------------------------------- tools
def get_question_details(post_id: int) -> dict:
    post = _get_json(f"{METACULUS_API}posts/{post_id}/")
    question = post.get("question") or {}
    return {
        "post_id": post.get("id"),
        "title": post.get("title"),
        "description": (question.get("description") or "")[:4000],
        "resolution_criteria": (question.get("resolution_criteria") or "")[:2000],
        "close_time": question.get("scheduled_close_time") or question.get("actual_close_time"),
        "status": question.get("status"),
    }


def search_market_odds_v1(question: str) -> tuple[dict, dict]:
    """The number-only contract: what the engine consumes, minus the guardrail.

    Returns (what the model sees, what the tool computed internally). The second
    dict exists only so the span can record the guardrail the model never saw.
    """
    raw = odds_fetcher.fetch_market_prob(question)
    public = {"market_probability": raw.get("market_prob")}
    sources = [
        {
            "provider": s.get("provider"),
            "market_question": (s.get("question") or "")[:160],
            "probability": round(float(s["prob"]), 4),
            "match_score": float(s.get("match_score") or 0.0),
        }
        for s in (raw.get("sources") or [])
    ]
    internal = {
        "confidence": raw.get("confidence"),
        "n_sources": len(sources),
        "best_match": max([s["match_score"] for s in sources] or [0.0]),
        "gate": odds_fetcher.usable(raw, min_confidence=CONFIDENCE_GATE).get("reason"),
        "sources": sources[:3],
    }
    return public, internal


def search_market_odds_v2(question_text: str, *, question: dict, run_id: str) -> tuple[dict, dict]:
    """Verified contract: every candidate is checked before it can become evidence."""
    raw = odds_fetcher.fetch_market_prob(question_text)
    gated = odds_fetcher.usable(raw, min_confidence=CONFIDENCE_GATE)

    candidates, seen = [], set()
    for source in sorted(raw.get("sources") or [], key=lambda s: -float(s.get("match_score") or 0)):
        provider = source.get("provider")
        if provider in seen:
            continue
        seen.add(provider)
        candidates.append(source)

    verified, rejected = [], []
    for source in candidates[:3]:
        verdict = verifier.verify(question, source, run_id=run_id)
        item = {
            "provider": source.get("provider"),
            "market_question": (source.get("question") or "")[:160],
            "probability": round(float(source["prob"]), 4),
            "match_score": round(float(source.get("match_score") or 0.0), 3),
            "verdict": verdict.get("reason") or verdict.get("stage"),
        }
        if verdict["same_event"]:
            verified.append(item)
        else:
            rejected.append({**item, "rejected_because": verdict.get("reason") or verdict.get("stage")})

    if raw.get("errors") and not candidates:
        status = "error"
    elif not candidates:
        status = "no_market"
    elif not verified:
        status = "rejected_mismatch"
    else:
        status = "ok"

    probability = None
    if verified:
        probability = round(sum(v["probability"] for v in verified) / len(verified), 4)

    envelope = {
        "status": status,
        "market_probability": probability if status == "ok" else None,
        "confidence": round(float(raw.get("confidence") or 0.0), 3),
        "verified_markets": verified,
        "rejected_candidates": rejected[:3],
        "gate": {"min_confidence": CONFIDENCE_GATE, "decision": gated.get("reason")},
        "usable_as_evidence": status == "ok",
    }
    if status == "no_market":
        envelope["note"] = "No market covers this question. There is no market-implied probability."
    elif status == "rejected_mismatch":
        envelope["note"] = (
            "Markets were found but each asks a different question. They are NOT this "
            "question's odds; do not cite them as a market probability."
        )
    elif status == "error":
        envelope["note"] = "Market providers failed; market data is unavailable."

    meta = {
        "tool": "search_market_odds",
        "prob": probability,
        "status": status,
        "confidence": envelope["confidence"],
        "best_match": max([c["match_score"] for c in verified] or [0.0]),
        "n_sources": len(verified),
        "gate": gated.get("reason"),
        "sources": verified,
        "rejected": rejected,
        "shown_to_model": probability is not None,
    }
    return envelope, meta


# ----------------------------------------------------------------- dispatch
def call_tool(config: str, name: str, args: dict, *, run_id: str, agent: str,
              question: dict) -> tuple[dict, dict]:
    """Execute a tool inside its own execute_tool span.

    Returns (what the model sees, normalized metadata for the run record).
    """
    schema = TOOL_SCHEMAS[name]
    if name == "search_market_odds" and config == "v1":
        schema = dict(schema)
        schema["description"] = (
            "Search prediction markets for this question and return the market-implied "
            "probability of Yes. Use it as the market anchor for your forecast."
        )
    started = tracing.span(
        run_id,
        f"execute_tool {name}",
        "gen_ai.execute_tool",
        {
            "gen_ai.operation.name": "execute_tool",
            "gen_ai.agent.name": agent,
            "gen_ai.pipeline.name": "metaculus-forecast-agent",
            "gen_ai.tool.name": name,
            "gen_ai.tool.description": schema["description"][:400],
            "gen_ai.tool.call.arguments": args,
            "forecast.config": config,
            "forecast.question_id": question["post_id"],
        },
    )
    meta: dict = {"tool": name}
    with started as sp:
        try:
            if name == "get_question_details":
                result = get_question_details(int(args.get("post_id") or question["post_id"]))
            elif name == "search_market_odds":
                query = str(args.get("question") or question["title"])
                if config in ("v1", "blind"):
                    result, internal = search_market_odds_v1(query)
                    # Observed inside the tool, recorded on the span, never handed to the model.
                    sp.set("forecast.market.internal_confidence", internal["confidence"])
                    sp.set("forecast.market.internal_best_match", round(internal["best_match"], 3))
                    sp.set("forecast.market.internal_n_sources", internal["n_sources"])
                    sp.set("forecast.market.internal_gate", internal["gate"])
                    # What the fetcher actually matched, for the trace reader.
                    sp.set("forecast.market.internal_sources", [
                        {"provider": x["provider"], "market_question": x["market_question"],
                         "probability": x["probability"], "match_score": x["match_score"]}
                        for x in (internal.get("sources") or [])
                    ])
                    prob = result.get("market_probability")
                    meta.update({
                        "prob": prob,
                        "status": "ok" if prob is not None else "no_data",
                        "confidence": internal["confidence"],
                        "best_match": round(internal["best_match"], 3),
                        "n_sources": internal["n_sources"],
                        "gate": internal["gate"],
                        "sources": internal["sources"],
                        "shown_to_model": prob is not None,
                    })
                else:
                    result, meta = search_market_odds_v2(query, question=question, run_id=run_id)
                    sp.set("forecast.market.verified", len(result.get("verified_markets") or []))
                    sp.set("forecast.market.rejected", len(result.get("rejected_candidates") or []))
                    sp.set("forecast.market.status", result.get("status"))
            elif name == "record_forecast":
                prob = float(args.get("probability_yes"))
                if not (0.0 < prob < 1.0):
                    raise ValueError(f"probability_yes out of range: {prob}")
                result = {
                    "recorded": True,
                    "probability_yes": round(prob, 4),
                    "stored": "dry-run (no forecast was submitted to Metaculus)",
                }
            else:
                raise ValueError(f"unknown tool {name}")
        except Exception as exc:  # tool failures are span status, not crashes
            sp.fail(exc)
            sp.set("forecast.tool.status", "error")
            result = {"error": f"{type(exc).__name__}: {exc}"}
            meta["status"] = "error"

        # Quality attributes that make the traces auditable at a glance.
        if name == "search_market_odds":
            if "status" in result:
                sp.set("forecast.market.status", result["status"])
                sp.set("forecast.market.confidence", result.get("confidence"))
                sp.set("forecast.market.gated_prob", result.get("market_probability"))
                best = max([s["match_score"] for s in result.get("sources") or []] or [0.0])
                sp.set("forecast.market.best_match", round(best, 3))
                sp.set("forecast.market.n_sources", len(result.get("sources") or []))
            else:
                # v1 contract: the confidence never leaves this process.
                prob = result.get("market_probability")
                sp.set("forecast.market.status", "ok" if prob is not None else "no_data")
                sp.set("forecast.market.gated_prob", prob)
        sp.set("gen_ai.tool.call.result", json.dumps(result, ensure_ascii=False)[:6000])
    return result, meta
