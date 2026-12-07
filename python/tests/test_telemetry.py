"""Usage capture per provider call, cost estimation and the listener hook."""

from __future__ import annotations

import contextlib

import pytest
from anthropic import Anthropic
from openai import OpenAI
from test_providers import SCHEMA, fake_api

from cookbook.llm import AnthropicClient, OllamaClient, OpenAIClient
from cookbook.telemetry import LlmCall, UsageMeter, add_listener, cost_usd, load_pricing, remove_listener


def test_anthropic_call_reports_usage() -> None:
    meter = UsageMeter()
    add_listener(meter)
    try:
        with fake_api(
            {
                "id": "msg_1",
                "type": "message",
                "role": "assistant",
                "model": "claude-sonnet-5-5",
                "content": [{"type": "text", "text": '{"ok": true}'}],
                "stop_reason": "end_turn",
                "stop_sequence": None,
                "usage": {"input_tokens": 1200, "output_tokens": 300},
            }
        ) as (url, seen):
            AnthropicClient(client=Anthropic(api_key="test", base_url=url, max_retries=0)).complete_json(
                "s", "u", "probe", SCHEMA
            )
    finally:
        remove_listener(meter)
    assert seen[0][1]["cache_control"] == {"type": "ephemeral"}  # automatic prompt caching is on by default
    (call,) = meter.calls
    assert (call.provider, call.model, call.operation, call.schema_name) == ("anthropic", "claude-sonnet-5-5", "chat", "probe")
    assert (call.input_tokens, call.output_tokens, call.error) == (1200, 300, None)
    summary = meter.summary()
    assert summary["by_model"]["anthropic/claude-sonnet-5-5"]["cost_usd"] == (1200 * 2.0 + 300 * 10.0) / 1_000_000
    assert summary["calls"] == 1 and summary["prices_as_of"]


def test_failed_call_is_recorded_with_error() -> None:
    meter = UsageMeter()
    add_listener(meter)
    try:
        with contextlib.suppress(Exception):
            OllamaClient(host="http://127.0.0.1:9").complete_json("s", "u", "probe", SCHEMA)
    finally:
        remove_listener(meter)
    assert meter.calls[0].error == "unreachable"


def test_cost_uses_wildcards_and_unknown_models() -> None:
    pricing = load_pricing()
    assert cost_usd(LlmCall("ollama", "qwen3:8b", "chat", None, 5000, 500), pricing) == 0.0
    assert cost_usd(LlmCall("openai", "some-future-model", "chat", None, 10, 10), pricing) is None
    assert cost_usd(LlmCall("openai", "gpt-5.4-mini", "chat", None, None, None), pricing) is None


def test_anthropic_cache_tokens_count_as_input_and_are_priced_separately() -> None:
    meter = UsageMeter()
    add_listener(meter)
    try:
        with fake_api(
            {
                "id": "msg_1",
                "type": "message",
                "role": "assistant",
                "model": "claude-sonnet-5-5",
                "content": [{"type": "text", "text": '{"ok": true}'}],
                "stop_reason": "end_turn",
                "stop_sequence": None,
                "usage": {
                    "input_tokens": 100,
                    "output_tokens": 50,
                    "cache_read_input_tokens": 3000,
                    "cache_creation_input_tokens": 400,
                },
            }
        ) as (url, _):
            AnthropicClient(client=Anthropic(api_key="test", base_url=url, max_retries=0)).complete_json(
                "s", "u", "probe", SCHEMA
            )
    finally:
        remove_listener(meter)
    (call,) = meter.calls
    assert (call.input_tokens, call.cache_read_tokens, call.cache_write_tokens) == (3500, 3000, 400)
    expected = (100 * 2.0 + 3000 * 0.10 + 400 * 2.50 + 50 * 10.0) / 1_000_000
    assert abs(cost_usd(call, load_pricing()) - expected) < 1e-12
    assert meter.summary()["by_model"]["anthropic/claude-sonnet-5-5"]["cache_read_tokens"] == 3000


def test_prompt_cache_can_be_switched_off(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("PROMPT_CACHE", "off")
    with fake_api(
        {
            "id": "msg_1",
            "type": "message",
            "role": "assistant",
            "model": "claude-sonnet-5-5",
            "content": [{"type": "text", "text": '{"ok": true}'}],
            "stop_reason": "end_turn",
            "stop_sequence": None,
            "usage": {"input_tokens": 1, "output_tokens": 1},
        }
    ) as (url, seen):
        AnthropicClient(client=Anthropic(api_key="test", base_url=url, max_retries=0)).complete_json("s", "u", "probe", SCHEMA)
    assert "cache_control" not in seen[0][1]


def test_openai_cached_tokens_are_read_from_usage_details() -> None:
    meter = UsageMeter()
    add_listener(meter)
    try:
        with fake_api(
            {
                "id": "resp_1",
                "object": "response",
                "created_at": 0,
                "model": "gpt-5.4-mini",
                "status": "completed",
                "output": [
                    {
                        "type": "message",
                        "id": "m1",
                        "role": "assistant",
                        "status": "completed",
                        "content": [{"type": "output_text", "text": '{"ok": true}', "annotations": []}],
                    }
                ],
                "parallel_tool_calls": True,
                "tool_choice": "auto",
                "tools": [],
                "usage": {
                    "input_tokens": 10_000,
                    "output_tokens": 100,
                    "total_tokens": 10_100,
                    "input_tokens_details": {"cached_tokens": 8_000},
                    "output_tokens_details": {"reasoning_tokens": 0},
                },
            }
        ) as (url, _):
            OpenAIClient(client=OpenAI(api_key="test", base_url=f"{url}/v1", max_retries=0)).complete_json(
                "s", "u", "probe", SCHEMA
            )
    finally:
        remove_listener(meter)
    (call,) = meter.calls
    assert (call.input_tokens, call.cache_read_tokens, call.cache_write_tokens) == (10_000, 8_000, None)
    expected = (2_000 * 0.75 + 8_000 * 0.075 + 100 * 4.5) / 1_000_000
    assert abs(cost_usd(call, load_pricing()) - expected) < 1e-12


def test_batch_calls_are_priced_with_the_batch_multiplier() -> None:
    pricing = load_pricing()
    normal = LlmCall("anthropic", "claude-sonnet-5-5", "chat", "route", 1_000, 100)
    batch = LlmCall("anthropic", "claude-sonnet-5-5", "chat", "batch:route", 1_000, 100)
    assert abs(cost_usd(batch, pricing) - cost_usd(normal, pricing) * 0.5) < 1e-12
