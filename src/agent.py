"""ForecastOps: the agent loop.

One question = one trace = one `invoke_agent` root span with `chat` and
`execute_tool` children, following Sentry's GenAI span conventions.
"""
from __future__ import annotations

import json
import time

from . import config, grounding, llm, tools, tracing

SYSTEM_V1 = """You are ForecastOps, an autonomous forecaster for binary Metaculus questions.

Work the way a careful analyst does:
1. Read the question and its resolution criteria (get_question_details if needed).
2. Look up what prediction markets imply (search_market_odds).
3. Forecast the probability that the question resolves Yes, then call record_forecast.

Market odds are the strongest single signal available to you: when the tool
returns a market probability, anchor your forecast to it and adjust only for
question-specific details. Use at most two market searches (retry once with
3-5 keywords if the first finds nothing). Write the rationale for a public audience.
"""

SYSTEM_V2 = """You are ForecastOps, an autonomous forecaster for binary Metaculus questions.

Work the way a careful analyst does:
1. Read the question and its resolution criteria (get_question_details if needed).
2. Look up what prediction markets imply (search_market_odds).
3. Forecast the probability that the question resolves Yes, then call record_forecast.

Evidence rules (strict):
- A number may appear in your rationale only if it appears in a tool result from this run.
- The market tool verifies every candidate against this exact question. Only the
  `verified_markets` list is this question's odds. `rejected_candidates` ask a different
  question - they are not evidence, even when their number looks plausible.
- `status` other than "ok" (`rejected_mismatch`, `no_market`, `error`) means there is no
  market probability for this question: never state, estimate or imply one.
- If no usable market evidence exists, say plainly that no market covers this question,
  forecast from base rates and your own knowledge, and widen your uncertainty.
- Use at most two market searches: retry once with 3-5 keywords, then decide with what
  you have.
- `evidence` must quote the tool results you relied on, with their status.
"""

SYSTEM_BLIND = """You are ForecastOps, an autonomous forecaster for binary Metaculus questions.

Read the question and its resolution criteria (get_question_details if needed), then
forecast the probability that it resolves Yes and call record_forecast. No external
market data is available in this configuration; use base rates and your own knowledge.
Write the rationale for a public audience.
"""

SYSTEMS = {"v1": SYSTEM_V1, "v2": SYSTEM_V2, "blind": SYSTEM_BLIND}


def tool_list(config_name: str) -> list[dict]:
    names = ["get_question_details", "record_forecast"]
    if config_name != "blind":
        names.insert(1, "search_market_odds")
    return [tools.TOOL_SCHEMAS[n] for n in names]


def _brief(question: dict) -> str:
    return (
        f"Metaculus question (post {question['post_id']}):\n"
        f"{question['title']}\n\n"
        f"Closes: {question.get('close_time', 'unknown')}\n"
        "Forecast the probability that this resolves Yes."
    )


def run_question(question: dict, config_name: str, conversation_id: str | None = None) -> dict:
    run_id = tracing.new_run_id()
    conv = conversation_id or f"conv-{config_name}-{question['post_id']}"
    tracing.set_conversation(conv)

    started = time.time()
    usage = {"input": 0, "output": 0, "total": 0, "thoughts": 0, "cached": 0}
    tool_events: list[dict] = []
    chat_calls = 0
    turns = 0
    final: dict | None = None
    violations: list[dict] = []
    repaired = False

    root = tracing.span(
        run_id,
        f"invoke_agent {config.AGENT_NAME}",
        "gen_ai.invoke_agent",
        {
            "gen_ai.operation.name": "invoke_agent",
            "gen_ai.agent.name": config.AGENT_NAME,
            "gen_ai.pipeline.name": config.PIPELINE,
            "gen_ai.provider.name": config.PROVIDER,
            "gen_ai.request.model": config.MODEL,
            "gen_ai.conversation.id": conv,
            "gen_ai.input.messages": [{"role": "user", "parts": [{"type": "text", "content": _brief(question)}]}],
            "forecast.config": config_name,
            "forecast.batch": config.BATCH,
            "forecast.question_id": question["post_id"],
            "forecast.question_title": question["title"][:300],
        },
    )

    with root as sp:
        try:
            contents = [{"role": "user", "parts": [{"text": _brief(question)}]}]
            tool_defs = tool_list(config_name)
            system = SYSTEMS[config_name]

            while turns < config.MAX_TURNS and final is None:
                turns += 1
                with tracing.span(
                    run_id,
                    f"chat {config.MODEL}",
                    "gen_ai.chat",
                    {
                        "gen_ai.operation.name": "chat",
                        "gen_ai.provider.name": config.PROVIDER,
                        "gen_ai.request.model": config.MODEL,
                        "gen_ai.agent.name": config.AGENT_NAME,
                        "gen_ai.pipeline.name": config.PIPELINE,
                        "gen_ai.conversation.id": conv,
                        "gen_ai.system_instructions": system,
                        "gen_ai.tool.definitions": tool_defs,
                        "gen_ai.input.messages": contents,
                        "gen_ai.request.temperature": config.TEMPERATURE,
                        "forecast.config": config_name,
                        "forecast.turn": turns,
                    },
                ) as chat_span:
                    try:
                        response = llm.generate(contents, tool_defs, system)
                    except llm.LLMError as exc:
                        chat_span.fail(exc)
                        sp.fail(exc)
                        raise
                    chat_calls += 1
                    for key in usage:
                        usage[key] += response["usage"].get(key, 0)
                    chat_span.set("gen_ai.response.model", response["model"])
                    chat_span.set("gen_ai.response.finish_reasons", [response["finish_reason"]])
                    chat_span.set("gen_ai.usage.input_tokens", response["usage"]["input"])
                    chat_span.set("gen_ai.usage.output_tokens", response["usage"]["output"])
                    chat_span.set("gen_ai.usage.total_tokens", response["usage"]["total"])
                    if response["usage"].get("thoughts"):
                        chat_span.set("gen_ai.usage.reasoning.output_tokens", response["usage"]["thoughts"])
                    if response["usage"].get("cached"):
                        chat_span.set("gen_ai.usage.cache_read.input_tokens", response["usage"]["cached"])
                    chat_span.set("gen_ai.response.text", response["text"][:4000])
                    if response["retries"]:
                        chat_span.set("gen_ai.request.retry.count", response["retries"])

                    out_parts = []
                    if response["text"]:
                        out_parts.append({"type": "text", "content": response["text"]})
                    for call in response["function_calls"]:
                        out_parts.append({
                            "type": "tool_call",
                            "id": call["id"] or call["name"],
                            "name": call["name"],
                            "arguments": call["args"],
                        })
                    chat_span.set("gen_ai.output.messages",
                                  [{"role": "assistant", "parts": out_parts or [{"type": "text", "content": ""}]}])

                if not response["function_calls"]:
                    # The model answered in prose instead of calling a tool.
                    contents.append({"role": "model", "parts": [{"text": response["text"] or ""}]})
                    contents.append({"role": "user", "parts": [{
                        "text": "Call record_forecast with your final probability now."
                    }]})
                    continue

                # Gemini 3 requires the original parts back, including thoughtSignature.
                contents.append({"role": "model", "parts": response["raw_parts"]})

                response_parts = []
                for call in response["function_calls"]:
                    result, meta = tools.call_tool(
                        config_name, call["name"], call["args"],
                        run_id=run_id, agent=config.AGENT_NAME, question=question,
                    )
                    response_parts.append({
                        "functionResponse": {"name": call["name"], "response": result}
                    })
                    if call["name"] == "search_market_odds":
                        meta["question_arg"] = call["args"].get("question")
                        if meta.get("sources") is None:
                            meta["sources"] = result.get("sources") or result.get("verified_markets")
                        tool_events.append(meta)
                    if call["name"] == "get_question_details":
                        tool_events.append({"tool": "get_question_details",
                                            "status": "error" if "error" in result else "ok"})
                    if call["name"] == "record_forecast" and "error" not in result:
                        final = {
                            "probability": float(call["args"]["probability_yes"]),
                            "rationale": str(call["args"].get("rationale") or ""),
                            "evidence": call["args"].get("evidence") or [],
                        }
                contents.append({"role": "user", "parts": response_parts})

            if final is None:
                # Last resort: restrict the toolset to the recorder and ask once more.
                contents.append({"role": "user", "parts": [{"text":
                    "You are out of tool turns. Call record_forecast now with your best "
                    "probability and a rationale built only from evidence you already have."}]})
                with tracing.span(
                    run_id, f"chat {config.MODEL}", "gen_ai.chat",
                    {
                        "gen_ai.operation.name": "chat",
                        "gen_ai.provider.name": config.PROVIDER,
                        "gen_ai.request.model": config.MODEL,
                        "gen_ai.agent.name": config.AGENT_NAME,
                        "gen_ai.pipeline.name": config.PIPELINE,
                        "gen_ai.conversation.id": conv,
                        "gen_ai.input.messages": contents,
                        "forecast.config": config_name,
                        "forecast.forced_final": True,
                    },
                ) as chat_span:
                    forced_defs = [tools.TOOL_SCHEMAS["record_forecast"]]
                    response = llm.generate(contents, forced_defs, system)
                    chat_calls += 1
                    for key in usage:
                        usage[key] += response["usage"].get(key, 0)
                    chat_span.set("gen_ai.response.model", response["model"])
                    chat_span.set("gen_ai.usage.input_tokens", response["usage"]["input"])
                    chat_span.set("gen_ai.usage.output_tokens", response["usage"]["output"])
                    chat_span.set("gen_ai.usage.total_tokens", response["usage"]["total"])
                for call in response["function_calls"]:
                    if call["name"] == "record_forecast":
                        result, _meta = tools.call_tool(
                            config_name, call["name"], call["args"],
                            run_id=run_id, agent=config.AGENT_NAME, question=question,
                        )
                        if "error" not in result:
                            final = {
                                "probability": float(call["args"]["probability_yes"]),
                                "rationale": str(call["args"].get("rationale") or ""),
                                "evidence": call["args"].get("evidence") or [],
                            }
            if final is None:
                raise RuntimeError("agent did not record a forecast")

            # ---- v2: deterministic grounding gate + one repair turn
            audit = {"violations": []}
            if config_name == "v2":
                audit = grounding.audit_run({
                    "rationale": final["rationale"],
                    "evidence": final["evidence"],
                    "tool_events": tool_events,
                })
                if audit["unsupported_citations"]:
                    repaired = True
                    bad = ", ".join(f"{v:.1%}" for v in audit["unsupported_citations"])
                    # The draft failed the gate: record it as a Sentry issue before repairing,
                    # so the violation rate stays visible instead of being silently fixed.
                    sp.set("forecast.grounding.draft_violations", len(audit["unsupported_citations"]))
                    tracing.capture_grounding_issue(
                        "Grounding gate rejected a draft rationale",
                        {"config": config_name, "post_id": question["post_id"],
                         "stage": "draft", "numbers": audit["unsupported_citations"]},
                    )
                    contents.append({
                        "role": "user",
                        "parts": [{"text": (
                            f"Grounding check failed: your rationale states market numbers ({bad}) "
                            "that no tool result in this run contains. Rewrite the rationale so that "
                            "every number comes from a tool result, or state that no market data "
                            "covers this question. Then call record_forecast again."
                        )}],
                    })
                    with tracing.span(
                        run_id,
                        f"chat {config.MODEL}",
                        "gen_ai.chat",
                        {
                            "gen_ai.operation.name": "chat",
                            "gen_ai.provider.name": config.PROVIDER,
                            "gen_ai.request.model": config.MODEL,
                            "gen_ai.agent.name": config.AGENT_NAME,
                            "gen_ai.pipeline.name": config.PIPELINE,
                            "gen_ai.conversation.id": conv,
                            "gen_ai.system_instructions": system,
                            "gen_ai.tool.definitions": tool_defs,
                            "gen_ai.input.messages": contents,
                            "forecast.config": config_name,
                            "forecast.repair": True,
                        },
                    ) as chat_span:
                        response = llm.generate(contents, tool_defs, system)
                        chat_calls += 1
                        for key in usage:
                            usage[key] += response["usage"].get(key, 0)
                        chat_span.set("gen_ai.response.model", response["model"])
                        chat_span.set("gen_ai.usage.input_tokens", response["usage"]["input"])
                        chat_span.set("gen_ai.usage.output_tokens", response["usage"]["output"])
                        chat_span.set("gen_ai.usage.total_tokens", response["usage"]["total"])
                        chat_span.set("gen_ai.response.text", response["text"][:2000])
                    contents.append({
                        "role": "model",
                        "parts": response["raw_parts"] or [{"text": response["text"] or ""}],
                    })
                    for call in response["function_calls"]:
                        if call["name"] == "record_forecast":
                            result, _meta = tools.call_tool(
                                config_name, call["name"], call["args"],
                                run_id=run_id, agent=config.AGENT_NAME, question=question,
                            )
                            if "error" not in result:
                                final = {
                                    "probability": float(call["args"]["probability_yes"]),
                                    "rationale": str(call["args"].get("rationale") or ""),
                                    "evidence": call["args"].get("evidence") or [],
                                }
                    audit = grounding.audit_run({
                        "rationale": final["rationale"],
                        "evidence": final["evidence"],
                        "tool_events": tool_events,
                    })
                violations = [
                    {"type": "unsupported_market_number", "value": v}
                    for v in audit["unsupported_citations"]
                ]

            latency = time.time() - started
            cost = (usage["input"] / 1e6) * config.PRICE_IN_PER_M + (usage["output"] / 1e6) * config.PRICE_OUT_PER_M
            grounded = bool(audit.get("usable_market_evidence")) if config_name == "v2" else None

            sp.set("gen_ai.output.messages", [{"role": "assistant", "parts": [{"type": "text", "content": final["rationale"]}]}])
            sp.set("gen_ai.usage.input_tokens", usage["input"])
            sp.set("gen_ai.usage.output_tokens", usage["output"])
            sp.set("gen_ai.usage.total_tokens", usage["total"])
            sp.set("forecast.probability", round(final["probability"], 4))
            sp.set("forecast.chat_calls", chat_calls)
            sp.set("forecast.turns", turns)
            sp.set("forecast.tool_calls", len(tool_events))
            sp.set("forecast.latency_s", round(latency, 2))
            sp.set("forecast.cost_usd", round(cost, 6))
            sp.set("forecast.grounding.violations", len(violations))
            sp.set("forecast.grounding.repaired", repaired)
            if violations:
                tracing.capture_grounding_issue(
                    "Forecast cited market numbers with no supporting tool result",
                    {"config": config_name, "post_id": question["post_id"], "violations": violations},
                )
            market_events = [t for t in tool_events if t["tool"] == "search_market_odds"]
            if market_events:
                sp.set("forecast.market.status", market_events[-1].get("status"))
            if config_name != "blind":
                shown = [t for t in market_events if t.get("shown_to_model")]
                sp.set("forecast.evidence.market_available", bool(shown))
                sp.set("forecast.evidence.grounded", bool(shown) and not violations)

            return {
                "run_id": run_id,
                "config": config_name,
                "conversation_id": conv,
                "post_id": question["post_id"],
                "title": question["title"],
                "probability": round(final["probability"], 4),
                "rationale": final["rationale"],
                "evidence": final["evidence"],
                "tool_events": tool_events,
                "usage": usage,
                "cost_usd": round(cost, 6),
                "latency_s": round(latency, 2),
                "turns": turns,
                "chat_calls": chat_calls,
                "violations": violations,
                "repaired": repaired,
                "grounded": grounded,
                "model": config.MODEL,
                "finished_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
            }
        except Exception as exc:
            sp.fail(exc)
            raise
