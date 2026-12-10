"""Live demo: run one question through both agents and print the trace as it happens.

    python -m src.demo_run 45230 v1
    python -m src.demo_run 45230 v2
"""
from __future__ import annotations

import json
import sys
import threading
import time

from . import agent, config, tracing

ICON = {
    "gen_ai.invoke_agent": "▸",
    "gen_ai.chat": "  chat",
    "gen_ai.execute_tool": "  tool",
}


def tail(path, stop: threading.Event, t0: float, start_offset: int = 0) -> None:
    seen = start_offset
    while not stop.is_set():
        if path.exists():
            with open(path, encoding="utf-8") as fh:
                fh.seek(seen)
                for line in fh:
                    seen += len(line.encode())
                    try:
                        rec = json.loads(line)
                    except ValueError:
                        continue
                    ts = max(0.0, rec["start"] - t0)
                    op = rec["op"]
                    label = ICON.get(op, op)
                    if op == "gen_ai.chat":
                        tok = rec["attrs"].get("gen_ai.usage.total_tokens", "?")
                        print(f"[{ts:6.2f}s]{label:<6} {tok:>5} tok  {rec['duration_ms']/1000:5.2f}s", flush=True)
                    elif op == "gen_ai.execute_tool":
                        name = rec["attrs"].get("gen_ai.tool.name", "?")
                        status = rec["attrs"].get("forecast.market.status", "")
                        print(f"[{ts:6.2f}s]{label:<6} {name:<22} {rec['duration_ms']/1000:5.2f}s  {status}", flush=True)
                    elif op == "gen_ai.invoke_agent":
                        who = rec["attrs"].get("gen_ai.agent.name", "?")
                        extra = ""
                        if who == "MarketVerifier":
                            extra = rec["attrs"].get("verifier.decision", "")
                        print(f"[{ts:6.2f}s] ▸ {who:<15} {extra}", flush=True)
        stop.wait(0.25)


def main() -> None:
    post_id = int(sys.argv[1])
    cfg = sys.argv[2] if len(sys.argv) > 2 else "v2"
    tracing.init()
    questions = [json.loads(l) for l in (config.DATA / "questions_market.jsonl").read_text().splitlines()]
    question = next(q for q in questions if q["post_id"] == post_id)

    print(f"\n=== ForecastOps · config {cfg} · post {post_id}")
    print(f"=== {question['title']}\n", flush=True)

    t0 = time.time()
    stop = threading.Event()
    start_offset = config.TRACE_MIRROR.stat().st_size if config.TRACE_MIRROR.exists() else 0
    thread = threading.Thread(target=tail, args=(config.TRACE_MIRROR, stop, t0, start_offset), daemon=True)
    thread.start()
    try:
        run = agent.run_question(question, cfg)
    finally:
        time.sleep(0.6)
        stop.set()
        thread.join(timeout=2)

    print(f"\n--- forecast: {run['probability']:.3f}")
    print(f"--- rationale: {run['rationale'][:400]}")
    print(f"--- tokens {run['usage']['total']} · cost ${run['cost_usd']:.5f} · {run['latency_s']}s\n", flush=True)
    tracing.flush()


if __name__ == "__main__":
    main()
