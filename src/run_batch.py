"""Run the agent over the frozen question set.

    python -m src.run_batch --config v1 --limit 30
    python -m src.run_batch --config v2 --limit 30
    python -m src.run_batch --config blind --limit 30

Each run is written to data/runs/{config}/{post_id}.json and emitted to Sentry
as one trace (invoke_agent ForecastOps) with chat + execute_tool children.
"""
from __future__ import annotations

import argparse
import json
import time
from pathlib import Path

from . import agent, config, tracing

QUESTIONS = config.DATA / "questions.jsonl"


def load_questions(limit: int, name: str = "questions.jsonl") -> list[dict]:
    path = config.DATA / name
    rows = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]
    return rows[:limit]


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--config", choices=["v1", "v2", "blind"], required=True)
    ap.add_argument("--limit", type=int, default=30)
    ap.add_argument("--offset", type=int, default=0)
    ap.add_argument("--sleep", type=float, default=0.5)
    ap.add_argument("--questions", default="questions.jsonl", help="file under data/")
    args = ap.parse_args()

    tracing.init()
    questions = load_questions(args.limit + args.offset, args.questions)[args.offset:]
    out_dir = config.RUNS / args.config
    out_dir.mkdir(parents=True, exist_ok=True)

    print(f"{args.config}: {len(questions)} questions, model={config.MODEL}")
    done = 0
    for question in questions:
        target = out_dir / f"{question['post_id']}.json"
        if target.exists():
            print("  skip", question["post_id"])
            continue
        started = time.time()
        try:
            run = agent.run_question(question, args.config)
        except Exception as exc:
            print(f"  FAIL {question['post_id']}: {type(exc).__name__}: {exc}")
            tracing.flush()
            continue
        target.write_text(json.dumps(run, ensure_ascii=False, indent=1), encoding="utf-8")
        done += 1
        print(
            f"  {question['post_id']}  p={run['probability']:.3f}  "
            f"tokens={run['usage']['total']:>5}  {run['latency_s']:>5.1f}s  "
            f"tools={len(run['tool_events'])}  viol={len(run['violations'])}  "
            f"{(time.time() - started):.0f}s wall"
        )
        tracing.flush()
        time.sleep(args.sleep)
    tracing.flush()
    print(f"done: {done} runs -> {out_dir}")


if __name__ == "__main__":
    main()
