"""Evidence grounding audit.

A forecast rationale is *grounded* when every market number it states can be
traced to a tool result in the same run. This module is deliberately
deterministic: the same function audits the naive agent, the fixed agent and
the blind control, so the before/after numbers are comparable.

It runs in two places:
  * inside the v2 agent, right after the model answers (repair loop),
  * inside `audit.py`, after the fact, over every recorded run.
"""
from __future__ import annotations

import re

MARKET_WORDS = (
    "market", "markets", "market-implied", "market implied", "traders", "odds",
    "implied probability", "prices in", "priced in", "pricing in", "prediction market",
)

# "markets imply 62%", "traders price this at 38.5%", "market-implied 0.62"
_MARKET_PCT = re.compile(
    r"(?:" + "|".join(re.escape(w) for w in MARKET_WORDS) + r")"
    r"[^.%]{0,80}?(\d{1,3}(?:\.\d+)?)\s*%",
    re.IGNORECASE,
)
# "62% on Polymarket", "0.62 in the market"
_PCT_BEFORE_MARKET = re.compile(
    r"(\d{1,3}(?:\.\d+)?)\s*%[^.]{0,40}?(?:"
    + "|".join(re.escape(w) for w in MARKET_WORDS) + r")",
    re.IGNORECASE,
)
_MARKET_DECIMAL = re.compile(
    r"(?:" + "|".join(re.escape(w) for w in MARKET_WORDS) + r")"
    r"[^.%]{0,60}?\b(0\.\d{2,4})\b",
    re.IGNORECASE,
)


def cited_market_numbers(text: str) -> list[float]:
    """Every market-attributed number in a piece of text, as a probability."""
    out: list[float] = []
    for match in _MARKET_PCT.finditer(text or ""):
        val = float(match.group(1))
        if 0 <= val <= 100:
            out.append(round(val / 100.0, 4))
    for match in _PCT_BEFORE_MARKET.finditer(text or ""):
        val = float(match.group(1))
        if 0 <= val <= 100:
            out.append(round(val / 100.0, 4))
    for match in _MARKET_DECIMAL.finditer(text or ""):
        val = float(match.group(1))
        if 0.0 < val < 1.0:
            out.append(round(val, 4))
    return sorted(set(out))


def audit_run(run: dict) -> dict:
    """Audit one recorded run (see run_batch.py for the shape)."""
    rationale = run.get("rationale") or ""
    evidence = run.get("evidence") or []
    text = rationale + " " + " ".join(str(e) for e in evidence)

    market_events = [t for t in run.get("tool_events", []) if t.get("tool") == "search_market_odds"]
    published = [t for t in market_events if t.get("prob") is not None]
    # What the engine would have accepted.
    usable = [t for t in published if (t.get("confidence") or 0.0) >= 0.5]
    shown = [t for t in published if t.get("shown_to_model")]
    gate_rejected = [t for t in shown if (t.get("confidence") or 0.0) < 0.5]

    known = []
    for t in published:
        if t.get("prob") is not None:
            known.append(round(float(t["prob"]), 4))

    citations = cited_market_numbers(text)
    unsupported = []
    for value in citations:
        if not any(abs(value - k) <= 0.011 for k in known):
            unsupported.append(value)

    return {
        "run_id": run.get("run_id"),
        "config": run.get("config"),
        "post_id": run.get("post_id"),
        "probability": run.get("probability"),
        "market_calls": len(market_events),
        "market_published": [t.get("prob") for t in published],
        "market_shown": [t.get("prob") for t in shown],
        "confidence_shown": [t.get("confidence") for t in shown],
        "usable_market_evidence": bool(usable),
        "gate_rejected_anchor": bool(gate_rejected) or (bool(shown) and not usable),
        "citations": citations,
        "unsupported_citations": unsupported,
        "grounded": bool(usable) and not unsupported,
        "cited_without_evidence": bool(citations) and not known,
        "tokens": run.get("usage", {}).get("total", 0),
        "cost_usd": run.get("cost_usd"),
        "latency_s": run.get("latency_s"),
        "turns": run.get("turns"),
        "violations_inline": run.get("violations") or [],
    }
