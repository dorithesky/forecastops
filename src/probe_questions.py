"""Probe which open questions actually have prediction-market coverage.

No model calls: this only asks the production odds fetcher (Polymarket,
Manifold, Kalshi) whether a candidate market exists. The agent experiment then
runs on questions where a market exists at all - the only population in which
"which market did it use" is a meaningful question.

    python -m src.probe_questions 60
"""
from __future__ import annotations

import json
import sys

from . import config, tools


def main(limit: int = 60) -> None:
    rows = [json.loads(line) for line in (config.DATA / "pool.jsonl").read_text(encoding="utf-8").splitlines()]
    out_path = config.DATA / "probe.json"
    existing = {}
    if out_path.exists():
        existing = {row["post_id"]: row for row in json.loads(out_path.read_text(encoding="utf-8"))}

    for row in rows[:limit]:
        if row["post_id"] in existing:
            continue
        try:
            raw, internal = tools.search_market_odds_v1(row["title"])
        except Exception as exc:
            existing[row["post_id"]] = {**row, "error": f"{type(exc).__name__}: {exc}"}
            print("ERR", row["post_id"], exc, flush=True)
            continue
        record = {
            **row,
            "market_prob": raw.get("market_probability"),
            "confidence": internal["confidence"],
            "n_sources": internal["n_sources"],
            "best_match": round(internal["best_match"], 3),
            "candidates": [
                {"provider": s["provider"], "question": s["market_question"], "match": s["match_score"]}
                for s in internal["sources"]
            ],
        }
        existing[row["post_id"]] = record
        print(f"{row['post_id']}  conf={record['confidence']}  n={record['n_sources']}  "
              f"best={record['best_match']}  {row['title'][:60]}", flush=True)
        out_path.write_text(json.dumps(list(existing.values()), ensure_ascii=False, indent=1), encoding="utf-8")

    out_path.write_text(json.dumps(list(existing.values()), ensure_ascii=False, indent=1), encoding="utf-8")
    covered = [r for r in existing.values() if r.get("n_sources")]
    print(f"\n{len(existing)} probed, {len(covered)} with at least one candidate market")


if __name__ == "__main__":
    main(int(sys.argv[1]) if len(sys.argv) > 1 else 60)
