// Usage, cost and tracing for every LLM call: OpenTelemetry GenAI spans plus a listener hook (e.g. UsageMeter).
// Without an OpenTelemetry SDK registered the spans are no-ops; with one they follow the GenAI semantic conventions:
// span "{operation} {model}", kind CLIENT, gen_ai.provider.name, gen_ai.operation.name, gen_ai.request.model,
// gen_ai.usage.input_tokens / output_tokens and, when reported, gen_ai.usage.cache_read.input_tokens /
// cache_creation.input_tokens. input_tokens is the total input, cached tokens included.
import { readFileSync } from "node:fs";
import { join } from "node:path";
import { SpanKind, SpanStatusCode, trace, type Span } from "@opentelemetry/api";
import { recipesDir } from "./assets.js";

const tracer = trace.getTracer("polyglot-ai-cookbook");

export interface LlmCall {
  provider: string;
  model: string;
  operation: "chat" | "embeddings";
  schema_name: string | null;
  input_tokens: number | null; // total input, cached tokens included
  output_tokens: number | null;
  cache_read_tokens: number | null; // part of input_tokens served from the provider's prompt cache
  cache_write_tokens: number | null; // part of input_tokens written to it
  duration_ms: number;
  error: string | null;
}

export type Listener = (call: LlmCall) => void;
const listeners: Listener[] = [];

export const addListener = (listener: Listener) => void listeners.push(listener);
export function removeListener(listener: Listener): void {
  const i = listeners.indexOf(listener);
  if (i >= 0) listeners.splice(i, 1);
}

export class Usage {
  input_tokens: number | null = null;
  output_tokens: number | null = null;
  cache_read_tokens: number | null = null;
  cache_write_tokens: number | null = null;

  /** input is the total input, including cache reads and writes. */
  set(
    input: number | null | undefined,
    output: number | null | undefined,
    cacheRead?: number | null,
    cacheWrite?: number | null,
  ): void {
    this.input_tokens = input ?? null;
    this.output_tokens = output ?? null;
    this.cache_read_tokens = cacheRead ?? null;
    this.cache_write_tokens = cacheWrite ?? null;
  }
}

/** Times the call, records the usage the callback sets, emits a span and notifies listeners (also on errors). */
export function observe<T>(
  provider: string,
  model: string,
  operation: LlmCall["operation"],
  schemaName: string | null,
  fn: (usage: Usage) => Promise<T>,
): Promise<T> {
  return tracer.startActiveSpan(
    `${operation} ${model}`,
    {
      kind: SpanKind.CLIENT,
      attributes: {
        "gen_ai.provider.name": provider,
        "gen_ai.operation.name": operation,
        "gen_ai.request.model": model,
      },
    },
    async (span) => {
      const usage = new Usage();
      const start = performance.now();
      let error: string | null = null;
      try {
        return await fn(usage);
      } catch (e) {
        error = (e as { code?: string }).code ?? (e as Error).name ?? "Error";
        span.setAttribute("error.type", error);
        span.setStatus({ code: SpanStatusCode.ERROR });
        throw e;
      } finally {
        record(span, usage, { provider, model, operation, schema_name: schemaName }, start, error);
      }
    },
  );
}

/** Usage attributes on the span, end it, notify the listeners. */
function record(
  span: Span,
  usage: Usage,
  call: Pick<LlmCall, "provider" | "model" | "operation" | "schema_name">,
  start: number,
  error: string | null,
): void {
  const attributes: Record<string, number | null> = {
    "gen_ai.usage.input_tokens": usage.input_tokens,
    "gen_ai.usage.output_tokens": usage.output_tokens,
    "gen_ai.usage.cache_read.input_tokens": usage.cache_read_tokens,
    "gen_ai.usage.cache_creation.input_tokens": usage.cache_write_tokens,
  };
  for (const [name, value] of Object.entries(attributes)) if (value !== null) span.setAttribute(name, value);
  span.end();
  const full: LlmCall = {
    ...call,
    input_tokens: usage.input_tokens,
    output_tokens: usage.output_tokens,
    cache_read_tokens: usage.cache_read_tokens,
    cache_write_tokens: usage.cache_write_tokens,
    duration_ms: performance.now() - start,
    error,
  };
  for (const listener of listeners.slice()) listener(full); // a snapshot: listeners may remove themselves
}

/** observe() for a stream: the span stays open until the last delta (or an error / early return by the consumer). */
export async function* observeStream(
  provider: string,
  model: string,
  source: (usage: Usage) => AsyncIterable<string>,
): AsyncGenerator<string> {
  const span = tracer.startSpan(`chat ${model}`, {
    kind: SpanKind.CLIENT,
    attributes: { "gen_ai.provider.name": provider, "gen_ai.operation.name": "chat", "gen_ai.request.model": model },
  });
  const usage = new Usage();
  const start = performance.now();
  let error: string | null = null;
  try {
    yield* source(usage);
  } catch (e) {
    error = (e as { code?: string }).code ?? (e as Error).name ?? "Error";
    span.setAttribute("error.type", error);
    span.setStatus({ code: SpanStatusCode.ERROR });
    throw e;
  } finally {
    record(span, usage, { provider, model, operation: "chat", schema_name: null }, start, error);
  }
}

export interface Pricing {
  as_of: string;
  models: Record<
    string,
    {
      input_per_mtok: number;
      output_per_mtok: number;
      cache_read_per_mtok?: number;
      cache_write_per_mtok?: number;
      batch_multiplier?: number;
    }
  >;
}

export const loadPricing = (): Pricing =>
  JSON.parse(readFileSync(join(recipesDir(), "pricing.json"), "utf-8")) as Pricing;

/** USD for one call from the list prices; null if the model is not in the table or tokens are unknown. */
export function costUsd(call: LlmCall, pricing: Pricing): number | null {
  const price = pricing.models[`${call.provider}/${call.model}`] ?? pricing.models[`${call.provider}/*`];
  if (!price || call.input_tokens === null) return null;
  const read = call.cache_read_tokens ?? 0;
  const write = call.cache_write_tokens ?? 0;
  const usd =
    (call.input_tokens - read - write) * price.input_per_mtok +
    read * (price.cache_read_per_mtok ?? price.input_per_mtok) +
    write * (price.cache_write_per_mtok ?? price.input_per_mtok) +
    (call.output_tokens ?? 0) * price.output_per_mtok;
  // Batch APIs bill a fraction of the list price
  const multiplier = call.schema_name?.startsWith("batch:") ? (price.batch_multiplier ?? 1) : 1;
  return (usd * multiplier) / 1_000_000;
}

interface Row {
  calls: number;
  errors: number;
  input_tokens: number;
  output_tokens: number;
  cache_read_tokens: number;
  cache_write_tokens: number;
  cost_usd: number | null;
}

/** Collects calls while registered; summary() totals them per provider/model with an estimated cost. */
export class UsageMeter {
  readonly calls: LlmCall[] = [];
  readonly listener: Listener = (call) => void this.calls.push(call);

  summary(pricing: Pricing = loadPricing()) {
    const byModel: Record<string, Row> = {};
    for (const call of this.calls) {
      const row = (byModel[`${call.provider}/${call.model}`] ??= {
        calls: 0,
        errors: 0,
        input_tokens: 0,
        output_tokens: 0,
        cache_read_tokens: 0,
        cache_write_tokens: 0,
        cost_usd: 0,
      });
      row.calls++;
      if (call.error) row.errors++;
      row.input_tokens += call.input_tokens ?? 0;
      row.output_tokens += call.output_tokens ?? 0;
      row.cache_read_tokens += call.cache_read_tokens ?? 0;
      row.cache_write_tokens += call.cache_write_tokens ?? 0;
      const cost = costUsd(call, pricing);
      row.cost_usd = cost === null || row.cost_usd === null ? null : row.cost_usd + cost;
    }
    const rows = Object.values(byModel);
    const total = rows.some((r) => r.cost_usd === null) ? null : rows.reduce((s, r) => s + (r.cost_usd ?? 0), 0);
    return { by_model: byModel, calls: this.calls.length, cost_usd: total, prices_as_of: pricing.as_of };
  }
}
