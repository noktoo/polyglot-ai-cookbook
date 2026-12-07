# Porting guide

Every language implementation follows the same rules, so recipes behave the same everywhere and share one set of tests. The reasoning behind these rules is in [the ADRs](adr/README.md).

## 1. Shared assets are the source of truth

For each recipe under `recipes/<path>/`:

| Asset | Rule |
|-------|------|
| `README.md` | Language-neutral spec: steps, control logic, input and result shape. |
| `prompts/*.md` | Prompt templates. Load at runtime, trim surrounding whitespace, replace `{{name}}`. Never copy prompts into code. |
| `schemas/*.json` | JSON Schema for each structured output. The file name (without `.json`) is the **schema name**. |
| `config.json` | Thresholds and constants. |
| `fixtures/cases.json` | Test cases: `input`, `mock` responses, `expect`ed result (subset match). |

Implementations find the assets through the environment variable `COOKBOOK_RECIPES_DIR` (default: `../recipes`, relative to the language folder).

Schemas use only features that **both** providers' strict modes support: `type` (including `["string","null"]`), `properties`, `required` (every property), `additionalProperties: false`, `items`, `enum`, `description`. No `minimum`/`maximum`/`format`: put such constraints in the description and check them in code.

## 2. One small LLM abstraction

```text
interface LlmClient {
  completeJson(system, user, schemaName, schema) -> JsonObject          // one call, native structured output
  chat(system, messages, tools?)                -> Turn                // multi-turn, optional tool use
  embed(texts)                                  -> number[][]          // embeddings, one vector per text, in input order
  streamText(system, messages)                  -> text deltas         // the answer as it arrives, no tools
  completeJsonBatch([{ id, system, user, schema_name, schema }]) -> [{ id, value | null, error | null }]
}
```

`completeJsonBatch` sends many independent `completeJson` requests through the provider's **batch API** (about half the price, results within 24 hours) and returns one item per request, **in request order**. `anthropic`: Message Batches API, `custom_id = "r<index>"`, `params` as in `completeJson` (plus the cache marker); poll `retrieve` every `BATCH_POLL_SECONDS` (10) until `processing_status = "ended"` or `BATCH_TIMEOUT_SECONDS` (86400) → `LlmError("timeout")`; results by `custom_id`: `succeeded` → first text block parsed as JSON, otherwise the result type (`errored`, `expired`, `canceled`) as `error`. `openai`: a JSONL file (`purpose: "batch"`) with one `POST /v1/responses` line per request (`custom_id`, body as in `completeJson`), `batches.create(endpoint "/v1/responses", completion_window "24h")`, poll until `completed | failed | expired | cancelled`; output and error files: `status_code 200` → `output_text` of the body parsed as JSON, else `errored`; requests without a line get `missing` (or the batch status). Text that is empty → `llm_error`. `ollama` and `mock`: sequential `completeJson`, `LlmError` codes as `error`, so a fixture replays the same way with and without batching. Telemetry: one call per batch, schema name `batch:<schema_name>`, usage summed and priced with the model's `batch_multiplier`.

`streamText` returns the idiomatic stream type per language: Python `Iterator[str]`, TypeScript `AsyncIterable<string>`, C# `IAsyncEnumerable<string>`, Java `void streamText(system, messages, Consumer<String> onDelta)`. Wiring: `anthropic` Messages API streaming (`content_block_delta` with `text_delta`; input tokens from `message_start`, output tokens from `message_delta`), `openai` Responses API with `stream: true` (`response.output_text.delta`; usage from `response.completed`), `ollama` `POST /api/chat` with `stream: true`, read as NDJSON (one object per line, `message.content` per line, token counts on the line with `done: true`, a line with `error` → `LlmError("stream_error")`), `mock` replays `mock["stream"]` (one array of chunks per call). Telemetry records the call when the stream ends ([ADR 0015](adr/0015-streaming-as-a-client-method-and-sse.md)).

`embed`: `openai` uses the Embeddings API (`text-embedding-3-small`), `ollama` uses `POST /api/embed` `{ model, input }` → `embeddings` (`embeddinggemma`), `anthropic` throws `LlmError("embeddings_unsupported")` (no embeddings API), `mock` always uses the **hash embedder** (spec in [hybrid-retrieval](../recipes/knowledge/hybrid-retrieval/README.md#embeddings)). The factory reads `EMBEDDING_PROVIDER` (`openai` \| `ollama` \| `hash`; default: the chat provider, `openai` for `anthropic`) and `EMBEDDING_MODEL`; when the embedding provider differs from the chat provider it wraps the client (`WithEmbeddings`): chat and structured output from one, embeddings from the other, created on first use.

`chat` uses a **provider-neutral message format** ([ADR 0008](adr/0008-provider-neutral-chat-and-tools.md)):

```text
Message = { role: "user" | "assistant", content }
        | { role: "assistant", content | null, tool_calls: [{ id, name, arguments (object) }] }
        | { role: "tool", tool_call_id, content (string, usually JSON) }
Turn    = { text | null, tool_calls: [{ id, name, arguments }] }
Tool    = { name, description, input_schema }      // shared as tools.json in the recipe folder
```

| Provider | `completeJson` | `chat` |
|----------|----------------|--------|
| `anthropic` | Messages API, `output_config.format = { type: "json_schema", schema }`, first text block parsed as JSON | Messages API with `tools[{ name, description, input_schema }]`. Assistant tool calls become `tool_use` blocks. **Consecutive** tool messages are merged into **one** user message of `tool_result` blocks. `tool_use` blocks in the response become `tool_calls` |
| `openai` | Responses API, `instructions = system`, `input = user`, `text.format = { type: "json_schema", name, schema, strict: true }`, parse `output_text` | Responses API with `tools[{ type: "function", name, description, parameters, strict: true }]`. Tool calls become `function_call` items (`call_id`, arguments as a JSON string), tool messages become `function_call_output` items. `function_call` output items become `tool_calls` |
| `ollama` | Native `POST {host}/api/chat`, plain HTTP (no SDK), `stream: false`. `messages = [{ role: "system", content: system }, { role: "user", content: user }]`, `format = schema`, parse `message.content` | Same endpoint with `tools[{ type: "function", function: { name, description, parameters } }]`. Assistant tool calls become `tool_calls[{ function: { name, arguments (object) } }]` (content `""` if null); tool messages become `{ role: "tool", content, tool_name }`, the name taken from the matching call of the preceding assistant message. Ollama's tool calls have no id: the adapter assigns `ollama_call_<n>` (counter per client instance). Arguments that arrive as a string are parsed |
| `mock` (tests only, built from a fixture) | Returns `mock[schemaName]` | Returns `mock["chat"]` |

Mock rules: an array is replayed item by item. It fails loudly on unknown keys or when the items run out. An item `{ "$error": "<code>" }` raises `LlmError(code)`. `overloaded`, `rate_limited` and `timeout` are **retryable**, every other code is permanent.

`LlmError` carries `code` and `retryable`. Adapters raise it for `stop_reason` `max_tokens` / `refusal` and for empty outputs. SDK exceptions for network and HTTP errors pass through, because the SDKs already retry those.

The Ollama adapter has no SDK, so it maps errors itself: connection refused → `unreachable` (message names the host and `ollama serve`), timeout (5 min, local models can be slow) → `timeout` (retryable), HTTP 404 → `model_not_found` (message suggests `ollama pull <model>`), 429 → `rate_limited` (retryable), 5xx → `overloaded` (retryable), other status → `http_<status>`, `done_reason: "length"` → `max_tokens`, empty or non-JSON content in `completeJson` → `llm_error`.

The factory reads `LLM_PROVIDER` (`anthropic` \| `openai` \| `ollama`), `LLM_MODEL` (optional) and the provider SDK's usual key variable (`ANTHROPIC_API_KEY`, `OPENAI_API_KEY`). Ollama reads `OLLAMA_HOST` (default `http://localhost:11434`; `http://` is added when the scheme is missing), `OLLAMA_API_KEY` (optional, sent as `Bearer` for ollama.com) and `OLLAMA_THINK` (optional: `true`, `false` or a model-defined level, sent as `think`; unset = model default).

Default models: `claude-sonnet-5-5`, `gpt-5.4-mini` and `qwen3:8b`. Override them with `LLM_MODEL`.

Why not a framework (LangChain, Semantic Kernel, Spring AI …)? The cookbook shows the patterns with **official SDKs and plain code**. Frameworks are a valid choice in production, but they hide what these recipes are meant to show ([ADR 0002](adr/0002-official-sdks-over-frameworks.md)).

## 3. Workflows are plain functions

- Signature: `run(llm, input) -> result`, with `input` and `result` exactly as described in the recipe's README.
- JSON field names stay `snake_case` in every language, so results can be compared across languages and the HTTP contract stays the same. Use attributes or naming strategies (`[JsonPropertyName]`, Jackson `SNAKE_CASE`) instead of renaming.
- No global client and no state carried between runs.
- Each language has one registry that maps a recipe **id** to its `run` function. Ids are the folder names: `01-prompt-chaining` for `recipes/workflows/01-prompt-chaining`, `eval-<name>` for `recipes/evals/<name>` `bb-<folder>` for `recipes/building-blocks/<folder>` and `mcp-<folder>` for `recipes/mcp/<folder>` (helper `recipePath(id)`). CLI, server and tests all go through this registry.
- Log every step (start, schema name, decision) through the language's standard logger.

## 4. Tests

Each implementation has one parameterised test per recipe that:

1. loads `fixtures/cases.json`,
2. runs the workflow with a `mock` client built from `case.mock`,
3. checks `case.expect` against the result as a **subset**: objects must contain at least the expected keys, arrays must have the same length and match element by element, scalars must be equal, `null` must be `null`.

These tests need no API key and run in CI. Live calls against a real provider are a separate, manual step (`LLM_PROVIDER=anthropic make run`).

## 5. HTTP contract (for the Angular client)

Any backend can serve the UI if it implements:

```text
GET  / and GET /api                       -> { "service": "polyglot-ai-cookbook", "endpoints": [...], "demo_mode": false, "docs": "..." }
GET  /api/recipes                         -> [{ "id": "01-prompt-chaining", "title": "...", "input_example": {...}, "streams": false }]
POST /api/recipes/{id}/run   body: input  -> 200 result | 400 { "error": "..." } | 502 { "error": "..." }
POST /api/recipes/{id}/stream body: input -> 200 text/event-stream | 404 (recipe does not stream) | 400 | 502
```

`GET /api/recipes` marks streaming recipes with `"streams": true`. The stream sends `event: delta` with `{ "text": "..." }` per chunk, then `event: done` with `{ "result": {...} }`. An error before the first delta gets a normal status (502); an error after it is sent as `event: error` with `{ "error": "..." }`. The server stops the upstream call when the client disconnects.

Rules every server follows: JSON bodies are compact UTF-8 (no HTML escaping) with `content-type: application/json; charset=utf-8`; a request body must be a JSON object of at most 64 KiB (else 400); unknown recipe or route → 404; `LlmError` → 502, anything else → 500 with `{ "error": "internal error" }`; `title` is the recipe README's first line without the `#`; `input_example` is the first fixture's input without `today` (evals: `{}`).

**Demo mode:** with `LLM_PROVIDER=mock` every recipe replays the mock of its first fixture, and `input_example` is that fixture's full input, so the UI works without API keys and the contract can be tested against any server: `python3 tools/contract_test.py http://127.0.0.1:3000` (standard library only; CI runs it against all four).

| Language | Server | Start |
|----------|--------|-------|
| TypeScript | `node:http` (`typescript/src/server.ts`) | `npm run serve` |
| Python | `http.server.ThreadingHTTPServer` (`python/src/cookbook/server.py`) | `uv run cookbook-server` |
| C# | ASP.NET Core minimal APIs (`csharp/src/Cookbook/Server.cs`) | `dotnet run --project src/Cookbook -- serve` |
| Java | JDK `com.sun.net.httpserver`, virtual threads (`java/src/main/java/cookbook/Server.java`) | `mvn -q compile exec:java -Dexec.args="serve"` |

All listen on `PORT` (default 3000), so the Angular dev proxy works with any of them.

**Optional hardening** (both off by default, same in every server):

- `API_TOKEN`: every request must carry `Authorization: Bearer <API_TOKEN>` (compared in constant time), else `401 { "error": "unauthorized" }` with `WWW-Authenticate: Bearer`.
- `RATE_LIMIT_PER_MINUTE`: POSTs (the calls that cost money) per client address in a fixed one-minute window; above the limit `429 { "error": "rate limit exceeded" }` with `Retry-After` in seconds until the window resets. C# uses ASP.NET Core's rate limiter, the others a small in-process counter.

Both are a floor, not an identity layer: in production put the server behind your gateway (OIDC, per-user quotas, TLS) and keep these as a second line. For the Angular dev server with a token, add `"headers": { "Authorization": "Bearer …" }` to `proxy.conf.json` locally; never ship the token to the browser.

## 6. MCP

- Use the **official MCP SDK** of each language and define server tools the SDK's idiomatic way. Names, descriptions, parameters and JSON results must match `recipes/mcp/support-server/README.md`.
- Tool results are **one text content block containing JSON**.
- Every agent connects to `MCP_SERVER_COMMAND` over stdio when it is set, so any language's agent can use any language's server. Otherwise it uses its own server: in-process where the SDK supports it (Python `Client(server)`, TypeScript `InMemoryTransport`, C# streams over pipes), as a stdio subprocess otherwise (Java).
- CI runs a cross-language interop job (Python agent ↔ TypeScript server).

## 7. Agentic RAG

- The tools are **plain code over the notes folder**, not an SDK feature. Results and error texts must match `recipes/knowledge/agentic-rag/fixtures/tools.json` exactly; every language tests them.
- Use the language's own regex engine, case-insensitive (Python `re.IGNORECASE`, JavaScript flag `i`, .NET `IgnoreCase | CultureInvariant` with a match timeout, Java `CASE_INSENSITIVE | UNICODE_CASE`). Fixtures only use the common subset of the four flavours.
- Path checks: resolve against the notes folder, follow symlinks where the file exists, require the parent to be exactly the notes folder.
- The final answer is a `submit_answer` tool call, not prose: that gives structured output through the same `chat` loop and lets code verify every citation before accepting it.

## 8. Retrieval

- Text rules are shared and exact: `tokenize` (lowercase, split on `[^a-z0-9]+`), FNV-1a 32 over UTF-8, `round4` = `floor(x * 10000 + 0.5) / 10000`. Use them instead of the language's own helpers (`round` is half-even in Python and .NET).
- Rankings sort by score descending and break ties by id with **ordinal** string comparison. Keep summation order as specified (BM25 terms in first-occurrence order, RRF over BM25 then dense) so floating-point results match.
- `fixtures/chunks.json` pins the chunker; the eval fixture pins the metrics to 4 decimals. Both must pass unchanged in every language.

## 9. Telemetry

- Every provider call (`completeJson`, `chat`, `embed`) runs inside `observe(provider, model, operation, schemaName)`: `operation` is `chat` (also for `completeJson`) or `embeddings`; the client sets input and output tokens from the response (`usage.input_tokens/output_tokens` for Anthropic and the Responses API, `usage.prompt_tokens` for OpenAI embeddings, `prompt_eval_count`/`eval_count` for Ollama; output 0 for embeddings).
- `observe` starts a span named `{operation} {model}` (kind CLIENT) with `gen_ai.provider.name` (`anthropic`, `openai`, `ollama`), `gen_ai.operation.name`, `gen_ai.request.model`, and on completion `gen_ai.usage.input_tokens` / `gen_ai.usage.output_tokens`; on failure `error.type` (the `LlmError` code, else the exception type) and error status. Instrumentation uses only the OpenTelemetry **API** (`opentelemetry-api`, `@opentelemetry/api`, `io.opentelemetry:opentelemetry-api`, .NET `ActivitySource("polyglot-ai-cookbook")`), so it costs nothing until an application registers an SDK.
- After every call, also on errors, listeners receive `LlmCall { provider, model, operation, schema_name, input_tokens, output_tokens, duration_ms, error, cache_read_tokens, cache_write_tokens }`. The mock client emits nothing.
- **Prompt caching.** `input_tokens` is always the **total** input, cached tokens included (as the GenAI conventions define it). `cache_read_tokens` / `cache_write_tokens` are the parts read from / written to the provider's prompt cache (null if the provider reports none) and go on the span as `gen_ai.usage.cache_read.input_tokens` / `gen_ai.usage.cache_creation.input_tokens`. Anthropic: every request carries the top-level `cache_control: { type: "ephemeral" }` (automatic caching; `PROMPT_CACHE=off` disables it); its `input_tokens` excludes the cache, so the adapter adds `cache_read_input_tokens` and `cache_creation_input_tokens` (in a stream: from `message_start`). OpenAI caches automatically; `cache_read_tokens = usage.input_tokens_details.cached_tokens`, writes are not reported. Ollama reports none.
- Cost = ((input − cache_read − cache_write) × `input_per_mtok` + cache_read × `cache_read_per_mtok` + cache_write × `cache_write_per_mtok` + output × `output_per_mtok`) / 1,000,000 with prices from `recipes/pricing.json`, looked up as `provider/model`, then `provider/*`; a missing cache price falls back to the input price. Calls whose schema name starts with `batch:` are multiplied by the model's `batch_multiplier` (0.5 for Anthropic and OpenAI). Unknown model or unknown input tokens → no cost (null), and a summary with any null row has a null total.
- `UsageMeter.summary()` → `{ by_model: { "provider/model": { calls, errors, input_tokens, output_tokens, cache_read_tokens, cache_write_tokens, cost_usd } }, calls, cost_usd, prices_as_of }`. The CLIs print it to stderr as `{ "usage": … }`.

