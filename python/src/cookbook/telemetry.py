"""Usage, cost and tracing for every LLM call: OpenTelemetry GenAI spans plus a listener hook (e.g. UsageMeter).

Each provider client wraps its calls in `observe(...)`. Without an OpenTelemetry SDK configured the spans are no-ops;
with one (OTLP exporter etc.) they follow the GenAI semantic conventions: span "{operation} {model}", kind CLIENT,
attributes gen_ai.provider.name, gen_ai.operation.name, gen_ai.request.model, gen_ai.usage.input_tokens/output_tokens
and, when the provider reports them, gen_ai.usage.cache_read.input_tokens / cache_creation.input_tokens.
input_tokens is the total input, cached tokens included (as the conventions define it).
"""

from __future__ import annotations

import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from typing import Any

from opentelemetry import trace

from cookbook.assets import recipes_dir

_tracer = trace.get_tracer("polyglot-ai-cookbook")


@dataclass
class LlmCall:
    provider: str
    model: str
    operation: str  # chat | embeddings
    schema_name: str | None = None
    input_tokens: int | None = None
    output_tokens: int | None = None
    duration_ms: float = 0.0
    error: str | None = None
    cache_read_tokens: int | None = None  # part of input_tokens served from the provider's prompt cache
    cache_write_tokens: int | None = None  # part of input_tokens written to it


Listener = Callable[[LlmCall], None]
_listeners: list[Listener] = []


def add_listener(listener: Listener) -> None:
    _listeners.append(listener)


def remove_listener(listener: Listener) -> None:
    if listener in _listeners:
        _listeners.remove(listener)


@dataclass
class _Usage:
    input_tokens: int | None = None
    output_tokens: int | None = None
    cache_read_tokens: int | None = None
    cache_write_tokens: int | None = None

    def set(
        self,
        input_tokens: int | None,
        output_tokens: int | None,
        cache_read_tokens: int | None = None,
        cache_write_tokens: int | None = None,
    ) -> None:
        """input_tokens is the total input, including cache reads and writes."""
        self.input_tokens, self.output_tokens = input_tokens, output_tokens
        self.cache_read_tokens, self.cache_write_tokens = cache_read_tokens, cache_write_tokens


@contextmanager
def observe(provider: str, model: str, operation: str, schema_name: str | None = None) -> Iterator[_Usage]:
    """Times the call, records usage set by the caller, emits a span and notifies listeners (also on errors)."""
    usage = _Usage()
    start = time.perf_counter()
    error: str | None = None
    with _tracer.start_as_current_span(f"{operation} {model}", kind=trace.SpanKind.CLIENT) as span:
        span.set_attribute("gen_ai.provider.name", provider)
        span.set_attribute("gen_ai.operation.name", operation)
        span.set_attribute("gen_ai.request.model", model)
        try:
            yield usage
        except Exception as e:
            error = getattr(e, "code", None) or type(e).__name__
            span.set_attribute("error.type", error)
            raise
        finally:
            if usage.input_tokens is not None:
                span.set_attribute("gen_ai.usage.input_tokens", usage.input_tokens)
            if usage.output_tokens is not None:
                span.set_attribute("gen_ai.usage.output_tokens", usage.output_tokens)
            if usage.cache_read_tokens is not None:
                span.set_attribute("gen_ai.usage.cache_read.input_tokens", usage.cache_read_tokens)
            if usage.cache_write_tokens is not None:
                span.set_attribute("gen_ai.usage.cache_creation.input_tokens", usage.cache_write_tokens)
            call = LlmCall(
                provider,
                model,
                operation,
                schema_name,
                usage.input_tokens,
                usage.output_tokens,
                (time.perf_counter() - start) * 1000,
                error,
                usage.cache_read_tokens,
                usage.cache_write_tokens,
            )
            for listener in list(_listeners):
                listener(call)


def load_pricing() -> dict[str, Any]:
    import json

    return json.loads((recipes_dir() / "pricing.json").read_text("utf-8"))


def cost_usd(call: LlmCall, pricing: dict[str, Any]) -> float | None:
    """USD for one call from the list prices; None if the model is not in the table or tokens are unknown."""
    models = pricing["models"]
    price = models.get(f"{call.provider}/{call.model}") or models.get(f"{call.provider}/*")
    if price is None or call.input_tokens is None:
        return None
    read, write = call.cache_read_tokens or 0, call.cache_write_tokens or 0
    uncached = call.input_tokens - read - write
    usd = (
        uncached * price["input_per_mtok"]
        + read * price.get("cache_read_per_mtok", price["input_per_mtok"])
        + write * price.get("cache_write_per_mtok", price["input_per_mtok"])
        + (call.output_tokens or 0) * price["output_per_mtok"]
    )
    if (call.schema_name or "").startswith("batch:"):
        usd *= price.get("batch_multiplier", 1.0)  # batch APIs bill a fraction of the list price
    return usd / 1_000_000


@dataclass
class UsageMeter:
    """Collects calls while registered; `summary()` totals them per provider/model with an estimated cost."""

    calls: list[LlmCall] = field(default_factory=list)

    def __call__(self, call: LlmCall) -> None:
        self.calls.append(call)

    def summary(self, pricing: dict[str, Any] | None = None) -> dict[str, Any]:
        pricing = pricing or load_pricing()
        rows: dict[str, dict[str, Any]] = {}
        for call in self.calls:
            key = f"{call.provider}/{call.model}"
            row = rows.setdefault(
                key,
                {
                    "calls": 0,
                    "errors": 0,
                    "input_tokens": 0,
                    "output_tokens": 0,
                    "cache_read_tokens": 0,
                    "cache_write_tokens": 0,
                    "cost_usd": 0.0,
                },
            )
            row["calls"] += 1
            row["errors"] += 1 if call.error else 0
            row["input_tokens"] += call.input_tokens or 0
            row["output_tokens"] += call.output_tokens or 0
            row["cache_read_tokens"] += call.cache_read_tokens or 0
            row["cache_write_tokens"] += call.cache_write_tokens or 0
            cost = cost_usd(call, pricing)
            row["cost_usd"] = None if cost is None or row["cost_usd"] is None else row["cost_usd"] + cost
        total_cost = None if any(r["cost_usd"] is None for r in rows.values()) else sum(r["cost_usd"] for r in rows.values())
        return {"by_model": rows, "calls": len(self.calls), "cost_usd": total_cost, "prices_as_of": pricing.get("as_of")}
