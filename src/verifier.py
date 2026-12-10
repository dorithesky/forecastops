"""MarketVerifier: is this prediction market actually asking the same question?

The production odds fetcher scores candidates by lexical overlap. That score is
what the engine treats as "confidence", and the traces showed what it misses:
"Will Zelenskyy be invited to the G20 summit" scoring 0.75 against "Will the G20
summit adopt a leaders' declaration by consensus", and being consumed as that
question's market odds.

The verifier is a second agent in the same trace. Stage 1 is deterministic
(numbers, years, horizon words, entity coverage). Only candidates that survive
the rules reach stage 2, a model judgement with a strict JSON verdict.
"""
from __future__ import annotations

import json
import re

from . import config, llm, tracing

STOP = {
    "will", "the", "a", "an", "of", "in", "on", "at", "to", "by", "for", "be", "is", "are",
    "before", "after", "than", "and", "or", "if", "any", "this", "that", "it", "its", "from",
    "with", "as", "has", "have", "by", "over", "under", "more", "less", "most", "least",
    "question", "market", "resolve", "resolved", "yes", "no", "does", "do", "did", "which",
}
NUMBER = re.compile(r"\d+(?:[.,]\d+)?")
MONTHS = ("january|february|march|april|may|june|july|august|september|october|november|december|"
          "jan|feb|mar|apr|jun|jul|aug|sep|sept|oct|nov|dec")
# Dates are not thresholds: "December 31, 2026" must not look like the numbers 31 and 2026.
DATE_RE = re.compile(rf"\b(?:{MONTHS})\b\.?\s*\d{{1,2}}(?:st|nd|rd|th)?(?:\s*,?\s*20\d\d)?|\b20\d\d\b|\b\d{{1,2}}/\d{{1,2}}", re.I)
# Only these count as decision thresholds worth comparing.
THRESHOLD = re.compile(r"\d+(?:[.,]\d+)?\s*(?:%|percent|k\b|m\b|bn\b|billion|million|thousand|\$)|\$\s*\d+")
HORIZON_WORDS = ("all-time", "all time", "record", "ever", "in history")
SCOPE = re.compile(r"\b(20\d\d)\b")

JUDGE_SYSTEM = """You compare a Metaculus question with a prediction-market question and decide
whether the market resolves on the SAME event, in the SAME direction, over the SAME horizon.

Answer only with JSON:
{"same_event": true|false, "direction": "same"|"inverted"|"unrelated",
 "horizon": "same"|"different", "confidence": 0.0-1.0, "reason": "<max 20 words>"}

Rules:
- same_event requires both questions to be true/false under the same real-world outcome.
- "All-time record" and "best in 2026" are different horizons -> same_event false.
- "Russia captures X" and "Ukraine controls X" are inverted directions -> same_event false.
- "0 vetoes overridden" and "any veto overridden" are different questions -> false.
- A candidate that is merely about the same people or event is not the same question.
"""


def _norm(text: str) -> str:
    return re.sub(r"[^a-z0-9%. ]", " ", (text or "").lower())


def _tokens(text: str) -> set[str]:
    return {w for w in re.findall(r"[a-z][a-z0-9%.-]+", _norm(text)) if w not in STOP and len(w) > 2}


def _thresholds(text: str) -> set[str]:
    stripped = DATE_RE.sub(" ", text)
    return {n.strip() for n in THRESHOLD.findall(stripped)}


PROPER = re.compile(r"\b([A-Z][a-zA-Z]{2,})\b")
GENERIC_CAPS = {"will", "the", "a", "an", "in", "on", "at", "before", "after", "by", "of", "and",
                "if", "does", "is", "are", "any", "this", "that", "how", "what", "when"}


def _proper_nouns(text: str) -> set[str]:
    return {w for w in PROPER.findall(text or "") if w.lower() not in GENERIC_CAPS}


def rule_check(question: str, market: str) -> dict:
    """Cheap, explainable rejection first: thresholds, years and horizon must agree."""
    q, m = _norm(question), _norm(market)
    q_nums, m_nums = _thresholds(q), _thresholds(m)
    extra_numbers = m_nums - q_nums
    if extra_numbers and q_nums:
        return {"pass": False, "reason": f"market decides on thresholds this question does not: {sorted(extra_numbers)}"}

    q_years, m_years = set(SCOPE.findall(q)), set(SCOPE.findall(m))
    if m_years and q_years and not (m_years & q_years):
        return {"pass": False, "reason": f"different horizon years: {sorted(m_years)} vs {sorted(q_years)}"}

    q_h = any(w in q for w in HORIZON_WORDS)
    m_h = any(w in m for w in HORIZON_WORDS)
    if q_h != m_h:
        return {"pass": False, "reason": "one question is about an all-time record, the other is year-scoped"}

    qt, mt = _tokens(question), _tokens(market)
    if qt and len(qt & mt) / len(qt) < 0.34:
        missing = sorted(qt - mt)[:4]
        return {"pass": False, "reason": f"key terms missing from market: {missing}"}

    q_proper, m_proper = _proper_nouns(question), _proper_nouns(market)
    if q_proper and m_proper and not (q_proper & m_proper):
        return {"pass": False, "reason": f"different named entities: {sorted(q_proper)[:3]} vs {sorted(m_proper)[:3]}"}

    if re.search(r"\b(0|zero|no)\b\s+\w+s?\b", m) and "0 " not in q:
        if "0" in m and "0" not in q:
            return {"pass": False, "reason": "market asks about zero occurrences, question asks about any"}

    return {"pass": True, "reason": "rules passed"}


def judge(question: str, market: str, resolution_criteria: str = "") -> dict:
    prompt = (
        f"Metaculus question:\n{question}\n\n"
        f"Resolution criteria (excerpt):\n{(resolution_criteria or '')[:700]}\n\n"
        f"Prediction-market question:\n{market}\n"
    )
    response = llm.generate(
        [{"role": "user", "parts": [{"text": prompt}]}],
        tools=None,
        system_instruction=JUDGE_SYSTEM,
        temperature=0.0,
        max_tokens=300,
    )
    text = response["text"].strip()
    match = re.search(r"\{.*\}", text, re.S)
    verdict = {}
    if match:
        try:
            verdict = json.loads(match.group(0))
        except ValueError:
            verdict = {}
    return {
        "verdict": verdict,
        "usage": response["usage"],
        "model": response["model"],
        "latency_s": response["latency_s"],
        "raw": text[:500],
    }


_CACHE: dict[tuple, dict] = {}


def verify(question: dict, market: dict, *, run_id: str) -> dict:
    """One verifier agent run per candidate market, as a child agent span.

    Verdicts are cached per (question, market) inside the process: the same
    candidate shows up in several rewrites of the same search.
    """
    cache_key = (question["post_id"], market.get("market_question") or market.get("question") or "")
    if cache_key in _CACHE:
        return {**_CACHE[cache_key], "cached": True}
    q_text = question["title"]
    m_text = market.get("market_question") or market.get("question") or ""
    with tracing.span(
        run_id,
        "invoke_agent MarketVerifier",
        "gen_ai.invoke_agent",
        {
            "gen_ai.operation.name": "invoke_agent",
            "gen_ai.agent.name": "MarketVerifier",
            "gen_ai.pipeline.name": config.PIPELINE,
            "gen_ai.provider.name": config.PROVIDER,
            "gen_ai.request.model": config.MODEL,
            "gen_ai.conversation.id": f"verify-{question['post_id']}",
            "gen_ai.input.messages": [{"role": "user", "parts": [{"type": "text", "content": q_text}]}],
            "forecast.verified_market": m_text[:200],
            "forecast.config": "v2",
            "forecast.question_id": question["post_id"],
        },
    ) as sp:
        rules = rule_check(q_text, m_text)
        sp.set("verifier.stage1.rules", rules)
        if not rules["pass"]:
            sp.set("verifier.decision", "rejected")
            sp.set("verifier.reason", rules["reason"])
            _CACHE[cache_key] = {"same_event": False, "stage": "rules", "reason": rules["reason"]}
            return _CACHE[cache_key]

        try:
            with tracing.span(
                run_id,
                f"chat {config.MODEL}",
                "gen_ai.chat",
                {
                    "gen_ai.operation.name": "chat",
                    "gen_ai.provider.name": config.PROVIDER,
                    "gen_ai.request.model": config.MODEL,
                    "gen_ai.agent.name": "MarketVerifier",
                    "gen_ai.pipeline.name": config.PIPELINE,
                    "gen_ai.system_instructions": JUDGE_SYSTEM,
                    "gen_ai.input.messages": [{"role": "user", "parts": [{"type": "text", "content": m_text}]}],
                    "forecast.config": "v2",
                },
            ) as chat_span:
                result = judge(q_text, m_text, question.get("description", ""))
                chat_span.set("gen_ai.response.model", result["model"])
                chat_span.set("gen_ai.usage.input_tokens", result["usage"]["input"])
                chat_span.set("gen_ai.usage.output_tokens", result["usage"]["output"])
                chat_span.set("gen_ai.response.text", result["raw"])
        except llm.LLMError as exc:
            sp.fail(exc)
            sp.set("verifier.decision", "unknown")
            return {"same_event": False, "stage": "judge_error", "reason": f"judge failed: {exc}"}

        verdict = result["verdict"] or {}
        same = bool(verdict.get("same_event")) and verdict.get("direction", "same") == "same"
        sp.set("verifier.stage2.verdict", verdict)
        sp.set("verifier.decision", "accepted" if same else "rejected")
        sp.set("verifier.reason", str(verdict.get("reason") or ""))
        _CACHE[cache_key] = {
            "same_event": same,
            "stage": "judge",
            "reason": str(verdict.get("reason") or ""),
            "confidence": verdict.get("confidence"),
            "direction": verdict.get("direction"),
            "horizon": verdict.get("horizon"),
        }
        return _CACHE[cache_key]
