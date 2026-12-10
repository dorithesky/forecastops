"""Audit every recorded run and produce the numbers used in the write-up.

    python -m src.audit            # table for all configs
    python -m src.audit --json     # machine-readable summary
"""
from __future__ import annotations

import argparse
import json
import statistics
from collections import defaultdict

from . import config, grounding


def load(configs: list[str]) -> dict[str, list[dict]]:
    out: dict[str, list[dict]] = {}
    for name in configs:
        directory = config.RUNS / name
        if not directory.exists():
            continue
        runs = []
        for path in sorted(directory.glob("*.json")):
            runs.append(json.loads(path.read_text(encoding="utf-8")))
        out[name] = runs
    return out


def summarize(runs: list[dict]) -> dict:
    audits = [grounding.audit_run(r) for r in runs]
    n = len(audits)
    if not n:
        return {"n": 0}
    latencies = [a["latency_s"] or 0 for a in audits]
    tokens = [a["tokens"] for a in audits]
    gate_cited = [a for a in audits if a["citations"] and a["gate_rejected_anchor"]]
    unsupported = [a for a in audits if a["unsupported_citations"]]
    cited_no_evidence = [a for a in audits if a["cited_without_evidence"]]
    grounded = [a for a in audits if a["grounded"]]
    return {
        "n": n,
        "runs": audits,
        "grounded_runs": len(grounded),
        "grounded_share": round(len(grounded) / n, 3),
        "cited_market": sum(1 for a in audits if a["citations"]),
        "cited_gated_anchor": len(gate_cited),
        "cited_gated_share": round(len(gate_cited) / n, 3),
        "unsupported_runs": len(unsupported),
        "unsupported_share": round(len(unsupported) / n, 3),
        "cited_without_evidence": len(cited_no_evidence),
        "tokens_total": sum(tokens),
        "tokens_mean": round(statistics.mean(tokens), 1),
        "cost_total": round(sum(a["cost_usd"] or 0 for a in audits), 5),
        "cost_mean": round(statistics.mean(a["cost_usd"] or 0 for a in audits), 6),
        "latency_p50": round(statistics.median(latencies), 2),
        "latency_p95": round(sorted(latencies)[max(0, int(0.95 * n) - 1)], 2),
        "tokens_per_grounded": round(sum(tokens) / len(grounded), 1) if grounded else None,
        "cost_per_grounded": round(sum(a["cost_usd"] or 0 for a in audits) / len(grounded), 6) if grounded else None,
    }


def describe_gated(summary: dict) -> list[dict]:
    rows = []
    for a in summary.get("runs", []):
        if a["citations"] and a["gate_rejected_anchor"]:
            rows.append({
                "post_id": a["post_id"],
                "cited": a["citations"],
                "published": a["market_published"],
                "confidence": a["confidence_shown"],
                "probability": a["probability"],
            })
    return rows


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--configs", default="blind,v1,v2")
    args = ap.parse_args()

    data = load([c.strip() for c in args.configs.split(",") if c.strip()])
    summaries = {name: summarize(runs) for name, runs in data.items()}

    if args.json:
        print(json.dumps({k: {kk: vv for kk, vv in v.items() if kk != "runs"} for k, v in summaries.items()},
                         indent=1, ensure_ascii=False))
        return

    header = f"{'config':6} {'n':>3} {'grounded':>9} {'gated cite':>11} {'unsupported':>12} {'tok/run':>8} {'$/run':>9} {'p50 s':>6}"
    print(header)
    print("-" * len(header))
    for name in ("blind", "v1", "v2"):
        s = summaries.get(name)
        if not s or not s["n"]:
            continue
        print(f"{name:6} {s['n']:>3} {s['grounded_share']:>9.0%} {s['cited_gated_share']:>11.0%} "
              f"{s['unsupported_share']:>12.0%} {s['tokens_mean']:>8.0f} {s['cost_mean']:>9.5f} {s['latency_p50']:>6.1f}")

    for name, s in summaries.items():
        if not s["n"]:
            continue
        print(f"\n[{name}] tokens per grounded forecast: {s['tokens_per_grounded']}, "
              f"cost per grounded forecast: ${s['cost_per_grounded']}")
        for row in describe_gated(s):
            print("   gated citation:", row)

    # Effect of an anchor the engine would have rejected: distance from the blind estimate.
    blind = {r["post_id"]: r["probability"] for r in data.get("blind", [])}
    for name in ("v1", "v2"):
        if name not in summaries:
            continue
        deltas = []
        for a in summaries[name]["runs"]:
            base = blind.get(a["post_id"])
            if base is None or a["probability"] is None:
                continue
            if a["citations"]:
                deltas.append(abs(a["probability"] - base))
        if deltas:
            print(f"[{name}] with a market citation, mean |p - blind p| = "
                  f"{100 * statistics.mean(deltas):.1f} pts (n={len(deltas)})")

    out = config.DATA / "audit_summary.json"
    out.write_text(json.dumps({k: {kk: vv for kk, vv in v.items() if kk != "runs"} for k, v in summaries.items()},
                              indent=1, ensure_ascii=False), encoding="utf-8")
    print(f"\nwrote {out}")


if __name__ == "__main__":
    main()
