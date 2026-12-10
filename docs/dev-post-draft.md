---
title: My Forecasting Agent Took a 52% Position From a Bird-Flu Market. Sentry Traces Showed Me Where the Evidence Broke.
published: false
tags: sentrychallenge, ai, observability, python
---

> This is a submission for the Sentry Agent Tracing Challenge.

## What I Built

**ForecastOps** is the analyst layer of a forecasting bot that actually competes: it runs on
live Metaculus binary questions, and the bot account it serves has submitted 76 forecasts in
the current tournament season. The agent reads a question and its resolution criteria, looks up
what prediction markets think, and records a probability with a rationale a human can read.

The interesting part is not the prompt. It is the tool contract between the agent and a
production module I already had: an odds fetcher that searches Polymarket, Manifold and Kalshi,
scores candidate markets against the question, and blends them into one market-implied
probability with a `confidence` value and a gate:

```python
def usable(result, *, min_confidence=0.5):
    """Engine-side guardrail: drop the market signal when it is not trustworthy."""
    if result["market_probability"] is None:
        return {"market_prob": None, "reason": "no_match"}
    if result["confidence"] < min_confidence:
        return {"market_prob": None, "reason": "low_confidence"}
    return {"market_prob": result["market_probability"], "reason": "ok"}
```

When I added the LLM layer, the tool I gave it returned exactly one field:

```python
{"market_probability": 0.514543}
```

The confidence, the matched market titles, and the reason the engine would have discarded the
number all stayed inside the process. That one line is the bug this post is about, and Sentry
is what made it visible.

- **Model:** `gemini-3.1-flash-lite` (free tier, real inference on every run)
- **Instrumentation:** `sentry-sdk==3.0.2`, manual `gen_ai.*` spans (`invoke_agent`, `chat`,
  `execute_tool`), `set_conversation_id` per question, token usage from the provider response,
  plus a few domain attributes (`forecast.market.status`, `forecast.market.confidence`,
  `forecast.grounding.violations`).
- **Design under test:** one tool contract vs. another. Everything else — model, prompt
  skeleton, questions, temperature — held fixed.

## Demo

The demo is a live run of the same question through both versions, plus the Sentry views used
below: **[demo video — link]**

## Code

The repository is available at **[repository link]**.

```
python -m src.build_questions 70        # freeze a pool of open Metaculus questions
python -m src.probe_questions 70        # which of them have a prediction market at all
python -m src.run_batch --config v1 --questions questions_market.jsonl
python -m src.run_batch --config v2 --questions questions_market.jsonl
python -m src.report                    # the tables below, computed from the run records
```

## How I Traced My Agent with Sentry

Each question is one trace and one conversation:

```
invoke_agent ForecastOps            (root span, gen_ai.conversation.id = conv-v1-45230)
├── chat gemini-3.1-flash-lite      (gen_ai.usage.*, gen_ai.input.messages, tool definitions)
├── execute_tool get_question_details
├── chat gemini-3.1-flash-lite
├── execute_tool search_market_odds (gen_ai.tool.call.arguments / .result + domain attributes)
├── chat gemini-3.1-flash-lite
└── execute_tool record_forecast
```

In the fixed version there is a second agent inside the same trace:

```
invoke_agent ForecastOps
├── ...
├── execute_tool search_market_odds
│   ├── invoke_agent MarketVerifier   (verifier.decision, verifier.reason)
│   │   └── chat gemini-3.1-flash-lite
│   ├── invoke_agent MarketVerifier
│   └── invoke_agent MarketVerifier
└── ...
```

Because the spans carry real model and token data, Sentry's **Agents** view immediately
attributed cost to the two agents (ForecastOps vs MarketVerifier) and tool calls to
`search_market_odds` (335), `get_question_details` (227) and `record_forecast` (214). I did not
build a dashboard for this; the semantic conventions did.

## What the Traces Showed

### 1. How the agent performs (latency, tokens, cost)

I ran three arms over the 16 questions (out of a 70-question pool) where at least one
prediction market existed at all — 48 fully traced runs:

| arm | runs | tokens/run | cost/run | p50 latency | p95 latency | runs with a market anchor |
|---|---|---|---|---|---|---|
| blind (no market tool) | 16 | 1,474 | $0.00021 | 13.5 s | 20.5 s | — |
| **v1** number-only tool | 16 | 2,874 | $0.00034 | 21.5 s | 46.8 s | **16/16** |
| **v2** verified evidence | 16 | 4,034 | $0.00048 | 32.9 s | 137.2 s | 11/16 |

Two things stand out before any bug talk. v1 anchored on a market in **every single run** — the
agent was never without a number to lean on. And the p95 latency is not model latency: 35 chat
spans in the batch carry at least one retry (`gen_ai.request.retry.count`), and the slowest of
them is 106.9 s for a single call that spent most of it in rate-limit backoff. A latency dashboard
that folds retries into the model span measures my quota, not my agent.

### 2. What went wrong

I sorted the runs by what the market span actually returned, and one run stopped me:

**[screenshot 02 — conv-v1-45230]**

The question is *"Will the United States attack Oman before 2027?"*. The agent recorded
**0.515**. The tool span says 32 B of output: `{"market_probability": 0.514543}`.

The span attributes say where that number came from:

**[screenshot 03 — v1 span attributes]**

```
forecast.market.internal_gate        low_confidence
forecast.market.internal_confidence  0.449
forecast.market.internal_best_match  0.467
forecast.market.internal_sources     [{ provider: manifold,
                                        market_question: "Above 0 human H5N1 cases in the
                                                          United States during 2027",
                                        probability: 0.514543 }, ...]
```

The market the agent was "anchoring" on was a **bird-flu question**. The engine's own gate had
already decided this signal was too weak (`0.449 < 0.5`) — and the model never saw any of it,
because the tool contract dropped everything except the number. The agent wrote a confident
rationale about geopolitical escalation around a public-health market.

It is not one bad match. In the same batch:

| question | market the fetcher matched | market p | v1 | no-evidence baseline |
|---|---|---|---|---|
| Will the US attack Oman before 2027? | Above 0 human H5N1 cases in the US during 2027 | 0.51 | **0.52** | 0.05 |
| Will the NPP win a majority in Sri Lanka? | Will People's Alliance win the most seats in Fiji? | 0.34 | **0.34** | 0.65 |
| Will Putin visit the US in December 2026? | Will Trump meet with Putin by December 31, 2026? | 0.03 | **0.03** | 0.65 |
| Will Avengers: Doomsday set the all-time record? | Will it have the best opening weekend *in 2026*? | 0.95 | **0.28** | 0.45 |
| Will Venezuela announce an election before 2027? | Will Venezuela *hold* an election before 2027? | 0.01 | **0.26** | 0.85 |

Across the 16 questions, **7 had a candidate market that asks a different question**. On those
seven, v1 sat a mean **37.8 points** away from its own no-evidence estimate, and in two runs its
probability was the wrong market's number to within two points. Mean over all 16: v1 29.2 pts
from the baseline.

So the guardrail existed — and it was measuring the wrong thing. `confidence` is built from a
lexical match score. "Putin visits the US" and "Trump meets Putin" share almost every word and
are different questions; "0 human H5N1 cases" and "attack Oman" share almost none, yet the
blend still produced one clean number.

### 3. How I fixed it

Three changes, all visible in the trace:

**a) The tool contract carries provenance, not a number.**

```python
{
  "status": "rejected_mismatch",          # ok | rejected_mismatch | no_market | error
  "market_probability": null,
  "verified_markets": [],
  "rejected_candidates": [
    {"provider": "manifold",
     "market_question": "Above 0 human H5N1 cases in the United States during 2027",
     "probability": 0.514543,
     "rejected_because": "The questions concern entirely different topics: military conflict
                          versus public health statistics."}
  ],
  "note": "Markets were found but each asks a different question. They are NOT this question's
           odds; do not cite them as a market probability."
}
```

**b) A second agent verifies identity before similarity.** `MarketVerifier` runs as a child
`invoke_agent` span. Stage 1 is deterministic (thresholds excluding dates, horizon years,
all-time vs year-scoped, entity coverage); only survivors reach stage 2, a model judgement with
a strict JSON verdict (`same_event`, `direction`, `horizon`). The forecaster's system prompt then
says the only evidence is `verified_markets` with `status: "ok"`.

**c) A deterministic grounding gate after the answer.** The rationale is parsed for
market-attributed numbers and each one is checked against the tool results of the same run. If a
draft cites a number no tool produced, the agent gets one repair turn, the span records
`forecast.grounding.draft_violations`, and a Sentry issue is raised with the number and the
question — so the violation rate stays a time series instead of being silently fixed.

Result on the same 16 questions:

| | v1 | v2 |
|---|---|---|
| candidates verified as the same question | — | 12 |
| candidates rejected as a different question | — | 7 |
| runs anchored on an unverified market | 16/16 | **0/16** |
| unsupported market numbers in rationales | 0 | 0 |
| mean distance from the no-evidence baseline | 29.2 pts | **19.3 pts** |
| tokens/run · cost/run | 2,874 · $0.00034 | 4,034 · $0.00048 |

**[screenshot 04 — conv-v2-45230 MarketVerifier rejection]**

On the Oman question, v2 rejected all six candidates and forecast **0.05** with no market
citation, against a no-evidence estimate of 0.05 and v1's 0.52. Same model, same question, same
tools — only the contract changed.

## Traces and Screenshots

1. **Agents overview** — runs, tool calls and cost split by agent (ForecastOps 227,
   MarketVerifier 50) across the whole experiment.
   **[screenshot 01]**
2. **Conversation `conv-v1-45230`** — the failing run, timeline + the 32 B tool result.
   **[screenshot 02]**
3. **Span attributes of `execute_tool search_market_odds`** — the matched market titles and the
   `low_confidence` gate that never reached the model. **[screenshot 03]**
4. **Conversation `conv-v2-45230` — `MarketVerifier`** — the rejection, with the reason on the
   child agent span. **[screenshot 04]**

## Bonus

**Conversations.** Every question is a conversation id (`conv-v2-45230`), so a two-month
production run becomes a browsable list of "what did the agent know when it decided". The
Conversations table is what made the comparison between configs cheap: I searched
`conv-v1-*` vs `conv-v2-*` instead of re-reading logs.

**Broken tool calls — the silent kind.** Nothing threw. `execute_tool` spans all ended `ok`; the
agent had no errors and its JSON was valid every time. The failure lived in a span attribute
(`forecast.market.status: rejected_mismatch`, gate `low_confidence`). That is the case I would
not have caught with HTTP status codes, retries or final-answer grading: every individual call
succeeded and the answer was still built on someone else's question.

**Wasted tokens.** v2 costs 40% more tokens per forecast (2,874 → 4,034) and 60% more wall time,
all of it verification. The honest framing is cost per *grounded* forecast: 5,382 tokens per
verified anchor versus a number that looked 40% cheaper and was wrong on 7 of 16 questions. The
42 s and 107 s spans in the traces are the same lesson from the other side — they are free-tier
429 backoffs, not thinking, and they were only obvious because retry count lives on the span.

## Limitations

- The 16 questions are **open**, so this measures evidence provenance, not accuracy. I make no
  scoring claim.
- n = 16, one model, one market region, one bot. The comparison is paired, but small.
- The verifier is precision-first and it over-rejects: it rejected *"Will Gadi Eisenkot be the
  next Prime Minister of Israel?"* for *"…serving as PM on December 31, 2026?"* on horizon
  grounds and left one question without an anchor. Recall is the next thing to fix, and the
  trace is where I would measure it: `verifier.decision` is already an attribute.
- The odds fetcher's thresholds are tuned for the bot's tournament windows; a different market
  coverage would change how often a candidate exists at all (23% of the 70-question pool here).
