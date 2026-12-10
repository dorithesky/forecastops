"""Runtime configuration for the ForecastOps agent."""
from __future__ import annotations

import os
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

# Minimal .env loader (no dependency): values already in the environment win.
_env = ROOT / ".env"
if _env.exists():
    for _line in _env.read_text(encoding="utf-8").splitlines():
        _line = _line.strip()
        if not _line or _line.startswith("#") or "=" not in _line:
            continue
        _k, _v = _line.split("=", 1)
        os.environ.setdefault(_k.strip(), _v.strip().strip('"').strip("'"))

# Model under test. gemini-3.5-flash-lite is the cheap tier the bot actually runs on.
MODEL = os.environ.get("FORECAST_MODEL", "gemini-3.5-flash-lite")
PROVIDER = "google"

AGENT_NAME = "ForecastOps"
PIPELINE = "metaculus-forecast-agent"
PLANNER_AGENT = "ForecastPlanner"

ENVIRONMENT = os.environ.get("SENTRY_ENV", "dev-challenge")
RELEASE = os.environ.get("SENTRY_RELEASE", "forecast-agent@0.2.0")

# Public client key (safe to keep in the repo) – the ingest DSN of the
# `pickle-scout / forecast-agent` project.
DEFAULT_DSN = (
    "https://52df46ab0aa08197b9236f50fd5bba10"
    "@o4512575637422080.ingest.us.sentry.io/4512575648104448"
)

DATA = ROOT / "data"
RUNS = DATA / "runs"
TRACE_MIRROR = DATA / "trace_mirror.jsonl"

MAX_TURNS = 5

# Tag on every root span so a single experiment can be filtered in Sentry.
BATCH = os.environ.get("FORECAST_BATCH", "main")
TEMPERATURE = 0.2

# Prices used only for the local cost column (USD per 1M tokens). Sentry computes
# its own cost from the model id; this is the published Flash-Lite tier.
PRICE_IN_PER_M = 0.10
PRICE_OUT_PER_M = 0.40


def dsn() -> str:
    return os.environ.get("SENTRY_DSN", DEFAULT_DSN)


def api_key() -> str:
    key = os.environ.get("GEMINI_API_KEY", "")
    if not key:
        raise SystemExit("GEMINI_API_KEY is not set in the environment")
    return key
