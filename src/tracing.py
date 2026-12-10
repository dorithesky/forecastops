"""Sentry Agent Tracing wiring (sentry-sdk 3.x manual instrumentation).

Every agent run is one trace:
    invoke_agent ForecastOps            (root span, per question)
      ├── chat gemini-3.5-flash-lite
      ├── execute_tool get_market_odds
      ├── chat gemini-3.5-flash-lite
      └── execute_tool record_forecast

Span names and attributes follow Sentry's GenAI semantic conventions
(docs.sentry.io/platforms/python/agent-tracing/manual-instrumentation), and a
second copy of every finished span is written to data/trace_mirror.jsonl so the
audit script can reason over exactly the same data without the Sentry UI.
"""
from __future__ import annotations

import json
import os
import time
import uuid
from contextlib import contextmanager
from typing import Any

import sentry_sdk

from . import config


def _flatten(value: Any) -> Any:
    """Span attributes only accept primitives; everything else becomes JSON."""
    if isinstance(value, (str, int, float, bool)) or value is None:
        return value
    return json.dumps(value, ensure_ascii=False)[:8000]


def init() -> None:
    sentry_sdk.init(
        dsn=config.dsn(),
        environment=config.ENVIRONMENT,
        release=config.RELEASE,
        traces_sample_rate=1.0,
        # Prompts and responses are the evidence we are debugging.
        data_collection={"gen_ai": {"inputs": True, "outputs": True}},
    )


def _mirror(record: dict) -> None:
    config.DATA.mkdir(parents=True, exist_ok=True)
    with open(config.TRACE_MIRROR, "a", encoding="utf-8") as fh:
        fh.write(json.dumps(record, ensure_ascii=False) + "\n")


class Span:
    """Thin wrapper so a run can annotate spans and mirror them locally."""

    def __init__(self, inner, run_id: str, name: str, op: str):
        self.inner = inner
        self.run_id = run_id
        self.name = name
        self.op = op
        self.attrs: dict[str, Any] = {}
        self.error: str | None = None

    def set(self, key: str, value: Any) -> None:
        if value is None:
            return
        value = _flatten(value)
        self.attrs[key] = value
        try:
            self.inner.set_attribute(key, value)
        except Exception:  # pragma: no cover - attribute rejected by SDK
            pass

    def set_many(self, mapping: dict[str, Any]) -> None:
        for key, value in mapping.items():
            self.set(key, value)

    def fail(self, exc: BaseException) -> None:
        self.error = f"{type(exc).__name__}: {exc}"
        try:
            self.inner.status = "error"
            self.inner.set_attribute("error.type", type(exc).__name__)
            self.inner.set_attribute("sentry.status.message", repr(exc)[:500])
        except Exception:  # pragma: no cover
            pass


@contextmanager
def span(run_id: str, name: str, op: str, attributes: dict[str, Any] | None = None):
    attrs = {"sentry.op": op}
    attrs.update(attributes or {})
    started = time.time()
    with sentry_sdk.start_span(name=name, attributes={k: _flatten(v) for k, v in attrs.items()}) as inner:
        wrapper = Span(inner, run_id, name, op)
        for key, value in attrs.items():
            wrapper.attrs[key] = _flatten(value)
        try:
            yield wrapper
        finally:
            ended = time.time()
            _mirror({
                "run_id": run_id,
                "trace_id": getattr(inner, "trace_id", None),
                "span_id": getattr(inner, "span_id", None),
                "name": name,
                "op": op,
                "start": round(started, 4),
                "end": round(ended, 4),
                "duration_ms": round((ended - started) * 1000, 1),
                "error": wrapper.error,
                "attrs": wrapper.attrs,
            })


def set_conversation(conversation_id: str) -> None:
    try:
        sentry_sdk.ai.set_conversation_id(conversation_id)
    except Exception:  # pragma: no cover
        pass


def new_run_id() -> str:
    return uuid.uuid4().hex[:12]


def flush() -> None:
    try:
        sentry_sdk.flush(timeout=10)
    except Exception:  # pragma: no cover
        pass


def capture_grounding_issue(message: str, extra: dict) -> None:
    """A grounding violation is a real defect: put it in the issue stream too."""
    try:
        with sentry_sdk.new_scope() as scope:
            scope.set_tag("forecast.failure", "unsupported_evidence")
            scope.fingerprint = ["forecast-grounding", extra.get("config", "unknown")]
            scope.set_extra("forecast", extra)
            sentry_sdk.capture_message(message, level="warning")
    except Exception:  # pragma: no cover
        pass
