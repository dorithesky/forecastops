# ForecastOps — a forecasting agent whose evidence you can audit

A small, real agent that forecasts live Metaculus binary questions, instrumented with
[Sentry Agent Tracing](https://docs.sentry.io/platforms/python/agent-tracing/).

It exists to answer one question with data instead of opinion: **when an agent cites a
prediction market, is that market actually about the question?**

The answer, measured over 48 traced runs: not always — and the way the tool contract was
written made the failure invisible.

---

## The experiment

Three arms, same 16 questions, same model (`gemini-3.1-flash-lite`), same prompt skeleton:

| arm | market tool | what it returns |
|---|---|---|
| `blind` | none | no external evidence |
| `v1` | `search_market_odds_v1` | `{"market_probability": 0.5145}` |
| `v2` | `search_market_odds_v2` | typed envelope: `status`, `verified_markets`, `rejected_candidates`, caveats |

The questions are the open Metaculus binary questions (from a 70-question pool) that have at
least one candidate on Polymarket, Manifold or Kalshi — 16 of 70.

### Results (see `data/report.md`)

| arm | tokens/run | cost/run | p50 | runs with a market anchor |
|---|---|---|---|---|
| blind | 1,474 | $0.00021 | 13.5 s | — |
| v1 | 2,874 | $0.00034 | 21.5 s | 16/16 |
| v2 | 4,036 | $0.00048 | 34.6 s | 11/16 |

- 7 of the 16 questions had a candidate market that asks a **different question**.
- On those, v1 sat a mean **37.8 pts** from its own no-evidence estimate; v2 **16.1 pts**.
- v2 verified 12 candidates, rejected 7, and anchored on zero unverified markets.

## How it is traced

One question = one trace = one conversation:

```
invoke_agent ForecastOps
├── chat gemini-3.1-flash-lite          gen_ai.usage.*, input messages, tool definitions
├── execute_tool get_question_details
├── execute_tool search_market_odds     forecast.market.status / .confidence / .internal_sources
│   ├── invoke_agent MarketVerifier     verifier.decision / verifier.reason
│   └── invoke_agent MarketVerifier
└── execute_tool record_forecast
```

Domain attributes on the spans are what make the traces auditable months later:

| attribute | example | why |
|---|---|---|
| `forecast.market.status` | `rejected_mismatch` | the silent failure has a name |
| `forecast.market.confidence` | `0.449` | the engine's own gate value |
| `forecast.market.internal_sources` | `[{provider, market_question, probability}]` | what the fetcher actually matched |
| `verifier.decision` | `rejected` | per-candidate verdict on the child agent span |
| `forecast.grounding.violations` | `0` | unsupported numbers in the rationale |

## Running it

```bash
pip install -r requirements.txt
cp .env.example .env            # SENTRY_DSN, GEMINI_API_KEY, METACULUS_BOT_DIR

python -m src.build_questions 70        # pool of open binary questions
python -m src.probe_questions 70        # which ones have a prediction market
python -m src.run_batch --config blind --questions questions_market.jsonl
python -m src.run_batch --config v1    --questions questions_market.jsonl
python -m src.run_batch --config v2    --questions questions_market.jsonl
python -m src.report                    # tables + data/report.md
python -m pytest -q                     # offline checks on the decision logic
```

`src/demo_run.py <post_id> v1|v2` runs one question and prints the trace as it happens.

## Layout

```
src/
  tracing.py     Sentry init, span helper, local span mirror
  llm.py         Gemini REST client (function calling, retries, usage)
  tools.py       the two market tool contracts + question details + recorder
  verifier.py    MarketVerifier: rules then model judgement
  grounding.py   deterministic evidence audit
  agent.py       the agent loop (v1 / v2 / blind)
  run_batch.py   batch runner; one trace per question
  report.py      the numbers in the write-up
  demo_run.py    live trace printer
tests/           rule + grounding tests (no network)
```

## Notes

- The odds fetcher used here is the production module from my forecasting bot
  (`metaculus_bot/odds_fetcher.py`), imported read-only. It contains the `usable()` gate this
  project is about.
- No forecast is submitted to Metaculus: `record_forecast` is a dry run.
- Prompts and responses are recorded on the spans; no user data is involved.
