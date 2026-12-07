// Usage capture per provider call, cost estimation and the listener hook.
import { createServer } from "node:http";
import type { AddressInfo } from "node:net";
import Anthropic from "@anthropic-ai/sdk";
import { describe, expect, it } from "vitest";
import OpenAI from "openai";
import { AnthropicClient, OllamaClient, OpenAIClient } from "../src/llm.js";
import { UsageMeter, addListener, costUsd, loadPricing, removeListener, type LlmCall } from "../src/telemetry.js";

const SCHEMA = {
  type: "object",
  properties: { ok: { type: "boolean" } },
  required: ["ok"],
  additionalProperties: false,
};

async function serve(body: unknown) {
  const seen: Record<string, unknown>[] = [];
  const server = createServer(async (req, res) => {
    const chunks: Buffer[] = [];
    for await (const chunk of req) chunks.push(chunk as Buffer);
    seen.push(JSON.parse(Buffer.concat(chunks).toString()) as Record<string, unknown>);
    res.writeHead(200, { "content-type": "application/json" });
    res.end(JSON.stringify(body));
  });
  await new Promise<void>((r) => server.listen(0, "127.0.0.1", r));
  return { url: `http://127.0.0.1:${(server.address() as AddressInfo).port}`, seen, close: () => server.close() };
}

async function capture(fn: () => Promise<unknown>): Promise<LlmCall> {
  const meter = new UsageMeter();
  addListener(meter.listener);
  try {
    await fn();
  } finally {
    removeListener(meter.listener);
  }
  return meter.calls[0]!;
}

const anthropicMessage = (usage: Record<string, number>) => ({
  id: "msg_1",
  type: "message",
  role: "assistant",
  model: "claude-sonnet-5-5",
  content: [{ type: "text", text: '{"ok": true}' }],
  stop_reason: "end_turn",
  stop_sequence: null,
  usage,
});

describe("prompt caching", () => {
  it("anthropic: automatic caching on, cache tokens count as input and are priced separately", async () => {
    const api = await serve(
      anthropicMessage({
        input_tokens: 100,
        output_tokens: 50,
        cache_read_input_tokens: 3000,
        cache_creation_input_tokens: 400,
      }),
    );
    try {
      const llm = new AnthropicClient(undefined, new Anthropic({ apiKey: "test", baseURL: api.url, maxRetries: 0 }));
      const call = await capture(() => llm.completeJson("s", "u", "probe", SCHEMA));
      expect(api.seen[0]!.cache_control).toEqual({ type: "ephemeral" });
      expect([call.input_tokens, call.cache_read_tokens, call.cache_write_tokens]).toEqual([3500, 3000, 400]);
      expect(costUsd(call, loadPricing())).toBeCloseTo((100 * 2 + 3000 * 0.1 + 400 * 2.5 + 50 * 10) / 1_000_000, 12);
    } finally {
      api.close();
    }
  });

  it("anthropic: PROMPT_CACHE=off sends no cache_control", async () => {
    const api = await serve(anthropicMessage({ input_tokens: 1, output_tokens: 1 }));
    process.env.PROMPT_CACHE = "off";
    try {
      const llm = new AnthropicClient(undefined, new Anthropic({ apiKey: "test", baseURL: api.url, maxRetries: 0 }));
      await llm.completeJson("s", "u", "probe", SCHEMA);
      expect(api.seen[0]).not.toHaveProperty("cache_control");
    } finally {
      delete process.env.PROMPT_CACHE;
      api.close();
    }
  });

  it("openai: cached_tokens from the usage details", async () => {
    const api = await serve({
      id: "resp_1",
      object: "response",
      created_at: 0,
      model: "gpt-5.4-mini",
      status: "completed",
      output: [
        {
          type: "message",
          id: "m1",
          role: "assistant",
          status: "completed",
          content: [{ type: "output_text", text: '{"ok": true}', annotations: [] }],
        },
      ],
      usage: {
        input_tokens: 10_000,
        output_tokens: 100,
        total_tokens: 10_100,
        input_tokens_details: { cached_tokens: 8_000 },
        output_tokens_details: { reasoning_tokens: 0 },
      },
    });
    try {
      const llm = new OpenAIClient(undefined, new OpenAI({ apiKey: "test", baseURL: `${api.url}/v1`, maxRetries: 0 }));
      const call = await capture(() => llm.completeJson("s", "u", "probe", SCHEMA));
      expect([call.input_tokens, call.cache_read_tokens, call.cache_write_tokens]).toEqual([10_000, 8_000, null]);
      expect(costUsd(call, loadPricing())).toBeCloseTo((2_000 * 0.75 + 8_000 * 0.075 + 100 * 4.5) / 1_000_000, 12);
    } finally {
      api.close();
    }
  });
});

describe("telemetry", () => {
  it("records usage and cost for a provider call", async () => {
    const server = createServer((_, res) => {
      res.writeHead(200, { "content-type": "application/json" });
      res.end(
        JSON.stringify({
          id: "msg_1",
          type: "message",
          role: "assistant",
          model: "claude-sonnet-5-5",
          content: [{ type: "text", text: '{"ok": true}' }],
          stop_reason: "end_turn",
          stop_sequence: null,
          usage: { input_tokens: 1200, output_tokens: 300 },
        }),
      );
    });
    await new Promise<void>((r) => server.listen(0, "127.0.0.1", r));
    const meter = new UsageMeter();
    addListener(meter.listener);
    try {
      const url = `http://127.0.0.1:${(server.address() as AddressInfo).port}`;
      await new AnthropicClient(undefined, new Anthropic({ apiKey: "test", baseURL: url, maxRetries: 0 })).completeJson(
        "s",
        "u",
        "probe",
        SCHEMA,
      );
    } finally {
      removeListener(meter.listener);
      server.close();
    }
    expect(meter.calls).toHaveLength(1);
    expect(meter.calls[0]).toMatchObject({
      provider: "anthropic",
      model: "claude-sonnet-5-5",
      operation: "chat",
      schema_name: "probe",
      input_tokens: 1200,
      output_tokens: 300,
      error: null,
    });
    const summary = meter.summary();
    expect(summary.by_model["anthropic/claude-sonnet-5-5"]!.cost_usd).toBeCloseTo(
      (1200 * 2 + 300 * 10) / 1_000_000,
      12,
    );
  });

  it("records failed calls with their error code", async () => {
    const meter = new UsageMeter();
    addListener(meter.listener);
    try {
      await new OllamaClient(undefined, "http://127.0.0.1:9")
        .completeJson("s", "u", "probe", SCHEMA)
        .catch(() => undefined);
    } finally {
      removeListener(meter.listener);
    }
    expect(meter.calls[0]!.error).toBe("unreachable");
  });

  it("prices wildcards and leaves unknown models open", () => {
    const pricing = loadPricing();
    const call = (provider: string, model: string, input: number | null): LlmCall => ({
      provider,
      model,
      operation: "chat",
      schema_name: null,
      input_tokens: input,
      output_tokens: input,
      cache_read_tokens: null,
      cache_write_tokens: null,
      duration_ms: 0,
      error: null,
    });
    expect(costUsd(call("ollama", "qwen3:8b", 5000), pricing)).toBe(0);
    expect(costUsd(call("openai", "some-future-model", 10), pricing)).toBeNull();
    expect(costUsd(call("openai", "gpt-5.4-mini", null), pricing)).toBeNull();
  });
});

describe("batch pricing", () => {
  it("prices batch calls with the batch multiplier", () => {
    const pricing = loadPricing();
    const call = (schema: string): LlmCall => ({
      provider: "openai",
      model: "gpt-5.4-mini",
      operation: "chat",
      schema_name: schema,
      input_tokens: 1_000,
      output_tokens: 100,
      cache_read_tokens: null,
      cache_write_tokens: null,
      duration_ms: 0,
      error: null,
    });
    expect(costUsd(call("batch:route"), pricing)).toBeCloseTo(costUsd(call("route"), pricing)! * 0.5, 12);
  });
});
