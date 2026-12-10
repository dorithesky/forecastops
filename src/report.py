"""Build the before/after tables used in the write-up.

    python -m src.report            # prints markdown + writes data/report.md
"""
from __future__ import annotations

import json
import statistics as st
from pathlib import Path

from . import config, grounding

QUESTIONS = config.DATA / "questions_market.jsonl"


def load(cfg: str, post_id: int):
    path = config.RUNS / cfg / f"{post_id}.json"
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else None


def market_events(run: dict) -> list[dict]:
    return [t for t in run.get("tool_events", []) if t.get("tool") == "search_market_odds"]


def arm_stats(cfg: str, ids: list[int]) -> dict:
    runs = [r for r in (load(cfg, i) for i in ids) if r]
    tokens = [r["usage"]["total"] for r in runs]
    costs = [r["cost_usd"] for r in runs]
    lat = [r["latency_s"] for r in runs]
    anchored = [r for r in runs if any(t.get("prob") is not None for t in market_events(r))]
    return {
        "n": len(runs),
        "tokens_mean": round(st.mean(tokens)),
        "tokens_total": sum(tokens),
        "cost_mean": round(st.mean(costs), 5),
        "cost_total": round(sum(costs), 4),
        "lat_p50": round(st.median(lat), 1),
        "lat_p95": round(sorted(lat)[int(0.95 * (len(lat) - 1))], 1),
        "anchored_runs": len(anchored),
        "runs": runs,
    }


def main() -> None:
    ids = [json.loads(line)["post_id"] for line in QUESTIONS.read_text(encoding="utf-8").splitlines() if line.strip()]
    blind, v1, v2 = (arm_stats(c, ids) for c in ("blind", "v1", "v2"))

    rows, rejected_total, verified_total = [], 0, 0
    cited_wrong, moved = [], []
    for i in ids:
        a, b, c = load("v1", i), load("v2", i), load("blind", i)
        if not (a and b and c):
            continue
        rej = [x for t in market_events(b) for x in (t.get("rejected") or [])]
        ver = [x for t in market_events(b) for x in (t.get("sources") or [])]
        rejected_total += len(rej)
        verified_total += len(ver)
        v1_prob = [t["prob"] for t in market_events(a) if t.get("prob") is not None]
        v1_anchor = v1_prob[0] if v1_prob else None
        # Contaminated: the question had at least one candidate that the verifier
        # judged a different question, and v1 consumed a market anchor anyway.
        contaminated = bool(rej) and v1_anchor is not None
        exact_copy = contaminated and any(abs(a["probability"] - x["probability"]) <= 0.02 for x in rej)
        if contaminated:
            cited_wrong.append(i)
            moved.append(abs(a["probability"] - b["probability"]))
        rows.append({
            "post_id": i,
            "title": a["title"][:64],
            "blind": c["probability"],
            "v1": a["probability"],
            "v1_anchor": v1_anchor,
            "v1_contaminated": contaminated,
            "v1_exact_copy": exact_copy,
            "v2": b["probability"],
            "verified": len(ver),
            "rejected": len(rej),
            "reject_reason": (rej[0].get("rejected_because") if rej else ""),
        })

    lines = []
    lines.append("### Arms\n")
    lines.append("| arm | runs | tokens/run | cost/run | p50 latency | p95 latency | runs with a market anchor |")
    lines.append("|---|---|---|---|---|---|---|")
    for name, s in (("blind (no market tool)", blind), ("v1 (number-only tool)", v1), ("v2 (verified evidence)", v2)):
        lines.append(f"| {name} | {s['n']} | {s['tokens_mean']:,} | ${s['cost_mean']:.5f} | "
                     f"{s['lat_p50']}s | {s['lat_p95']}s | {s['anchored_runs']}/{s['n']} |")

    v1_gap = [abs(r["v1"] - r["blind"]) for r in rows]
    v2_gap = [abs(r["v2"] - r["blind"]) for r in rows]
    lines.append("\n### Distance from the no-evidence baseline\n")
    lines.append(f"- v1 mean |p - blind| = **{100*st.mean(v1_gap):.1f} pts**")
    lines.append(f"- v2 mean |p - blind| = **{100*st.mean(v2_gap):.1f} pts**")
    sub = [r for r in rows if r["v1_contaminated"]]
    if sub:
        d12 = [abs(r["v1"] - r["v2"]) for r in sub]
        d1b = [abs(r["v1"] - r["blind"]) for r in sub]
        d2b = [abs(r["v2"] - r["blind"]) for r in sub]
        copies = sum(1 for r in sub if r["v1_exact_copy"])
        lines.append(f"- {len(sub)} questions had a candidate market that the verifier rejected as a different question. "
                     f"On those: mean |v1-v2| = **{100*st.mean(d12):.1f} pts**, "
                     f"v1 sat **{100*st.mean(d1b):.1f} pts** from the no-market estimate vs v2 **{100*st.mean(d2b):.1f} pts**; "
                     f"in {copies} of them v1's probability equalled the wrong market's number within 2 pts.")

    lines.append("\n### Per question\n")
    lines.append("| post | question | blind | v1 | v1 anchor | contaminated | v2 | verified | rejected | why |")
    lines.append("|---|---|---|---|---|---|---|---|---|---|")
    for r in rows:
        anchor = "-" if r["v1_anchor"] is None else f"{r['v1_anchor']:.2f}"
        lines.append(f"| {r['post_id']} | {r['title']} | {r['blind']:.2f} | {r['v1']:.2f} | {anchor} | "
                     f"{'yes' if r['v1_contaminated'] else 'no'} | {r['v2']:.2f} | {r['verified']} | "
                     f"{r['rejected']} | {r['reject_reason'][:60]} |")

    v1_audit = [grounding.audit_run(r) for r in v1["runs"]]
    v2_audit = [grounding.audit_run(r) for r in v2["runs"]]
    lines.append("\n### Evidence quality\n")
    lines.append(f"- v1: {sum(1 for a in v1_audit if a['citations'])} of {len(v1_audit)} runs state a market number; "
                 f"{sum(1 for r in rows if r['v1_contaminated'])} of {len(rows)} were anchored on a different question.")
    lines.append(f"- v2: {verified_total} candidates verified as the same question, {rejected_total} rejected; "
                 f"{sum(1 for a in v2_audit if a['unsupported_citations'])} unsupported citations.")
    lines.append(f"- tokens per *verified* forecast: v2 {round(v2['tokens_total']/(verified_total or 1)):,}")

    text = "\n".join(lines)
    (config.DATA / "report.md").write_text(text, encoding="utf-8")
    print(text)


if __name__ == "__main__":
    main()
