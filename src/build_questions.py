"""Freeze the question set the agent runs on (no cherry-picking).

Takes the open binary Metaculus questions closest to closing, in API order,
and stores a snapshot so every arm of the experiment sees identical inputs.
"""
from __future__ import annotations

import json
import urllib.request
from pathlib import Path

from . import config

API = "https://www.metaculus.com/api/posts/"
UA = "pickle-scout-forecast-agent/0.2 (read-only research)"


def fetch_open_binary(limit: int = 30) -> list[dict]:
    out: list[dict] = []
    offset = 0
    while len(out) < limit and offset < 200:
        url = (
            f"{API}?statuses=open&forecast_type=binary&limit=25&offset={offset}"
            "&order_by=close_time&with_cp=false"
        )
        req = urllib.request.Request(url, headers={"User-Agent": UA})
        with urllib.request.urlopen(req, timeout=30) as res:
            data = json.loads(res.read().decode())
        rows = data.get("results") or []
        if not rows:
            break
        for row in rows:
            q = row.get("question") or {}
            if q.get("type") != "binary":
                continue
            close = q.get("scheduled_close_time") or q.get("actual_close_time")
            out.append({
                "post_id": row["id"],
                "question_id": q.get("id"),
                "title": row.get("title"),
                "close_time": close,
                "categories": [c.get("name") for c in (row.get("projects") or {}).get("category", [])]
                if isinstance(row.get("projects"), dict) else [],
            })
            if len(out) >= limit:
                break
        offset += 25
    return out


def main(limit: int = 30) -> None:
    questions = fetch_open_binary(limit)
    config.DATA.mkdir(parents=True, exist_ok=True)
    path = config.DATA / "questions.jsonl"
    with open(path, "w", encoding="utf-8") as fh:
        for q in questions:
            fh.write(json.dumps(q, ensure_ascii=False) + "\n")
    print(f"wrote {len(questions)} questions to {path}")
    for q in questions[:5]:
        print(" ", q["post_id"], q["title"][:70], "|", q["close_time"])


if __name__ == "__main__":
    import sys
    main(int(sys.argv[1]) if len(sys.argv) > 1 else 30)
