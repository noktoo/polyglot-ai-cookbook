# Polyglot AI Cookbook

LLM patterns as **language-neutral recipes**, each implemented in Python, TypeScript, C# and Java, plus Kotlin examples and an Angular UI. Based on [daveebbelaar/ai-cookbook](https://github.com/daveebbelaar/ai-cookbook) (MIT).

[![Open in GitHub Codespaces](https://github.com/codespaces/badge.svg)](https://codespaces.new/noktoo/polyglot-ai-cookbook?quickstart=1)

Try it without API keys: the Codespace starts the UI in demo mode (recipes replay their test fixtures) and opens it on port 4200. Locally the same is `LLM_PROVIDER=mock docker compose up --build`.

The idea: prompts, JSON schemas, thresholds and test cases live **once** in `recipes/`. Every language loads them at runtime and runs the same fixture tests. That keeps the ports identical in behaviour instead of slowly drifting apart.

## Layout

```text
recipes/workflows/<recipe>/   spec (README), prompts/, schemas/, config.json, fixtures/cases.json
recipes/building-blocks/<b>/  the eight building blocks (same asset layout, plus tools.json / data/ where needed)
recipes/mcp/                  MCP concepts, support-server spec and data, MCP agent
recipes/knowledge/<recipe>/   knowledge retrieval (agentic RAG, hybrid retrieval)
recipes/agents/               agent levels 4-5: harness and multi-agent, shared knowledge base and billing API
recipes/context/<recipe>/     combining sources (handbook + web) and handling untrusted content (prompt injection)
recipes/evals/<eval>/         eval spec, golden-set.json, config.json, fixtures/cases.json
docs/porting-guide.md         rules every implementation follows (+ HTTP contract)
docs/adr/                     architecture decision records
docs/best-practices.md        production checklist with sources
python/                       reference implementation (uv, pytest)
typescript/                   Node implementation + HTTP server for the UI (vitest); every language has the same server
csharp/                       .NET 10 implementation (xUnit v3)
java/                         Java 21 implementation (Maven, JUnit 5)
kotlin/                       Kotlin on top of the Java implementation: Flow streaming, idiomatic routing port
angular/                      UI client for the HTTP contract (no API keys in the browser)
```

## Recipes

✅ implemented and fixture-tested in that language. ☕ Kotlin runs the recipe through the Java implementation (`kotlin/` CLI: `recipe <id>`); the Kotlin-native ports (✅) show what Kotlin adds: sealed types, `Flow`. Every recipe also runs in the Angular UI against any of the four servers.

| Recipe | Pattern | Python | TS | C# | Java | Kotlin |
|--------|---------|:------:|:--:|:--:|:----:|:------:|
| [01 · Prompt chaining](recipes/workflows/01-prompt-chaining) | fixed steps + gate | ✅ | ✅ | ✅ | ✅ | ☕ |
| [02 · Routing](recipes/workflows/02-routing) | classify, then specialised handler | ✅ | ✅ | ✅ | ✅ | ✅ |
| [03 · Parallelization](recipes/workflows/03-parallelization) | concurrent guardrails | ✅ | ✅ | ✅ | ✅ | ☕ |
| [04 · Orchestrator–workers](recipes/workflows/04-orchestrator-workers) | runtime planning, workers, reviewer | ✅ | ✅ | ✅ | ✅ | ☕ |
| [05 · Evaluator–optimizer](recipes/workflows/05-evaluator-optimizer) | generate, check (code first, then LLM), revise | ✅ | ✅ | ✅ | ✅ | ☕ |

| Building block | Shows | Python | TS | C# | Java | Kotlin |
|----------------|-------|:------:|:--:|:--:|:----:|:------:|
| [01 · Intelligence](recipes/building-blocks/01-intelligence) | one plain LLM call | ✅ | ✅ | ✅ | ✅ | ☕ |
| [02 · Memory](recipes/building-blocks/02-memory) | stateless model, app-managed history | ✅ | ✅ | ✅ | ✅ | ☕ |
| [03 · Tools](recipes/building-blocks/03-tools) | tool calls executed by code in a bounded loop | ✅ | ✅ | ✅ | ✅ | ☕ |
| [04 · Validation](recipes/building-blocks/04-validation) | schema plus semantic checks, repair attempt | ✅ | ✅ | ✅ | ✅ | ☕ |
| [05 · Control](recipes/building-blocks/05-control) | LLM classifies, code decides | ✅ | ✅ | ✅ | ✅ | ☕ |
| [06 · Recovery](recipes/building-blocks/06-recovery) | retry with backoff, degrade, fall back | ✅ | ✅ | ✅ | ✅ | ☕ |
| [07 · Feedback](recipes/building-blocks/07-feedback) | asynchronous human approval | ✅ | ✅ | ✅ | ✅ | ☕ |
| [08 · Streaming](recipes/building-blocks/08-streaming) | the answer as text deltas, SSE to the UI | ✅ | ✅ | ✅ | ✅ | ✅ |

| MCP | Shows | Python | TS | C# | Java | Kotlin |
|-----|-------|:------:|:--:|:--:|:----:|:------:|
| [Support server](recipes/mcp/support-server) | MCP server with two tools, idiomatic per SDK | ✅ | ✅ | ✅ | ✅ | ☕ |
| [Agent](recipes/mcp/agent) | discovers MCP tools and bridges them into the tool loop; works with any language's server | ✅ | ✅ | ✅ | ✅ | ☕ |

| Agents | Shows | Python | TS | C# | Java | Kotlin |
|--------|-------|:------:|:--:|:--:|:----:|:------:|
| [Overview](recipes/agents) | the five levels of agent complexity, mapped to the recipes | | | | | |
| [Agent harness](recipes/agents/harness) | runtime with files and APIs, policy hooks in code, budgets, validated report | ✅ | ✅ | ✅ | ✅ | ☕ |
| [Multi-agent](recipes/agents/multi-agent) | orchestrator delegates to specialists with isolated contexts and least-privilege tools | ✅ | ✅ | ✅ | ✅ | ☕ |

| Context | Shows | Python | TS | C# | Java | Kotlin |
|---------|-------|:------:|:--:|:--:|:----:|:------:|
| [Web research](recipes/context/web-research) | handbook + web search + page fetch; domain allowlist in code, citations checked against what was fetched | ✅ | ✅ | ✅ | ✅ | ☕ |
| [Untrusted content](recipes/context/untrusted-content) | prompt-injection defence in layers: patterns in code, LLM screen, escaped data tags, no tools, output guard for links | ✅ | ✅ | ✅ | ✅ | ☕ |

| Eval | Measures | Python | TS | C# | Java | Kotlin |
|------|----------|:------:|:--:|:--:|:----:|:------:|
| [Routing accuracy](recipes/evals/routing-accuracy) | router of 02 against a golden set (accuracy, precision/recall per label) | ✅ | ✅ | ✅ | ✅ | ☕ |
| [Retrieval quality](recipes/evals/retrieval-quality) | every stage of hybrid retrieval (Recall@10, MRR@10, NDCG@10) | ✅ | ✅ | ✅ | ✅ | ☕ |
| [Agent trajectory](recipes/evals/agent-trajectory) | how the agent harness got there: tool order, forbidden tools, budget, outcome per scenario | ✅ | ✅ | ✅ | ✅ | ☕ |

| Knowledge | Shows | Python | TS | C# | Java | Kotlin |
|-----------|-------|:------:|:--:|:--:|:----:|:------:|
| [Agentic RAG](recipes/knowledge/agentic-rag) | the model searches files with `list_files`, `grep`, `read_file`; citations verified in code | ✅ | ✅ | ✅ | ✅ | ☕ |
| [Hybrid retrieval](recipes/knowledge/hybrid-retrieval) | BM25 + embeddings, Reciprocal Rank Fusion, LLM reranker; structure-aware chunking | ✅ | ✅ | ✅ | ✅ | ☕ |


## Providers

Each language has one small `LlmClient` abstraction (`completeJson` for structured output, `chat` for conversations and tool use, `embed` for retrieval) with four implementations:

- **Anthropic**: Messages API with native structured outputs (`output_config.format`)
- **OpenAI**: Responses API with a strict JSON schema
- **Ollama**: local models through the native `/api/chat` (JSON schema in `format`, function tools), plain HTTP without an SDK
- **Mock**: replays fixture responses, used by all tests (no API key needed)

Choose with `LLM_PROVIDER=anthropic|openai|ollama`, optionally `LLM_MODEL=...`. Keys: `ANTHROPIC_API_KEY`, `OPENAI_API_KEY` (see `.env.example`). Embeddings come from the same provider unless `EMBEDDING_PROVIDER=openai|ollama|hash` says otherwise; Anthropic has no embeddings API and falls back to OpenAI.

### Running locally with Ollama

```bash
ollama pull qwen3:8b                               # default model: tool calling + structured output, ~5 GB
export LLM_PROVIDER=ollama                         # OLLAMA_HOST defaults to http://localhost:11434
cd python && uv run cookbook bb-03-tools
```

Any Ollama model with tool and JSON schema support works via `LLM_MODEL`. Small models follow the schemas (Ollama enforces them) but make weaker decisions; run the [routing eval](recipes/evals/routing-accuracy) to compare.

## Usage, cost and tracing

Every provider call emits an OpenTelemetry span following the GenAI semantic conventions and reports its token usage. The CLIs print a summary per model with an estimated cost (list prices in [`recipes/pricing.json`](recipes/pricing.json), dated) to stderr, so stdout stays JSON. Prompt caching is on by default (Anthropic automatic caching, OpenAI caches by itself); cache reads and writes are reported and priced separately. Register an OpenTelemetry SDK in your app to export the spans; see [porting guide §9](docs/porting-guide.md#9-telemetry).

## Quick start

```bash
# Everything in containers: UI on http://localhost:4200 (API keys from .env)
docker compose up --build
docker compose --profile ollama up --build         # plus local Ollama models, no API keys (LLM_PROVIDER=ollama)

# Python
cd python && uv sync && uv run pytest
uv run cookbook 01-prompt-chaining                 # live call, uses the fixture's example input

# TypeScript
cd typescript && npm ci && npm test
npm run cookbook -- 02-routing '{"user_input": "Move the team meeting to Friday 3pm"}'
npm run serve                                      # HTTP API on :3000 (any language: see porting guide §5)
LLM_PROVIDER=mock npm run serve                    # demo mode: recipes replay their fixtures, no API keys
API_TOKEN=… RATE_LIMIT_PER_MINUTE=30 npm run serve  # optional bearer token and rate limit (all servers)

# Angular (with the TS server running)
cd angular && npm ci && npm start                  # http://localhost:4200, proxies /api to :3000

# C#
cd csharp && dotnet test --project tests/Cookbook.Tests
dotnet run --project src/Cookbook -- 03-parallelization

# Java
cd java && mvn verify
mvn -q compile exec:java -Dexec.args="04-orchestrator-workers"

# Kotlin (uses the Java implementation)
cd kotlin && mvn -f ../java install -DskipTests && mvn verify
```

## What is not ported, and where to look

The original also has examples that demonstrate one library or one vendor product rather than a pattern. They are not ported, because the library is the point:

| Original | Instead |
|----------|---------|
| `knowledge/docling`: PDF/DOCX/HTML to structured text, chunking, embedding | Use [Docling](https://github.com/docling-project/docling) directly (Python, CLI, or [docling-serve](https://github.com/docling-project/docling-serve) over HTTP; [docling-java](https://github.com/docling-project/docling-java) for the JVM). Its chunks can feed [hybrid retrieval](recipes/knowledge/hybrid-retrieval). |
| `knowledge/mem0`: long-term user memory (cloud, OSS, Docker) | Use [Mem0](https://github.com/mem0ai/mem0) (Python and TypeScript SDKs, REST for other languages). The pattern underneath, the application owns and passes the memory, is in [02 · Memory](recipes/building-blocks/02-memory). |
| `models/*`: provider feature tours (OpenAI endpoints, Assistants, Whisper …) | The provider cookbooks in [docs/official-cookbooks.md](docs/official-cookbooks.md). |
| `mcp/servers/youtube`, `roadmaps`, `tools/uv-guide` | Out of scope. |

## Adding a recipe

1. Write the spec in `recipes/<area>/<recipe>/README.md`: steps, control logic, input and result shape.
2. Add the prompts, schemas, `config.json` and `fixtures/cases.json` (at least one happy path and one early exit).
3. Implement it in Python first (reference), register it, and get the fixture tests green.
4. Port it to the other languages until their fixture tests pass too.
5. Keep the linters green; CI enforces them: Python `uv run ruff check && uv run ruff format --check && uv run mypy`, TypeScript and Angular `npm run lint` (oxlint + Prettier), C# `dotnet format whitespace --folder --verify-no-changes`, Java `scripts/format.sh --check` (google-java-format, AOSP style), Kotlin `scripts/lint.sh` (ktlint).
6. Add a line under **Unreleased** in [CHANGELOG.md](CHANGELOG.md).

See [docs/porting-guide.md](docs/porting-guide.md) for the conventions (schema subset, naming, mock semantics, HTTP contract).

## Architecture and best practices

- [docs/adr/](docs/adr): the architecture decisions behind this repo (shared assets, SDKs over frameworks, structured outputs, mock-based tests, backend proxy, linking official cookbooks, evals, neutral chat and tool format, MCP, agentic RAG, Ollama, embeddings, agent runtime, telemetry)
- [docs/best-practices.md](docs/best-practices.md): a production checklist (resilience, cost, observability, evals, security, data residency) with sources
- Every recipe has a **Production notes** section with pattern-specific advice

## Official cookbooks

For the official example collections per language (Anthropic, OpenAI, Spring AI, LangChain4j, Microsoft, Vercel AI SDK, Angular, Koog) and which of them implement the same patterns, see [docs/official-cookbooks.md](docs/official-cookbooks.md).

## Staying current

| What | How |
|------|-----|
| SDK and tool versions | Dependabot opens weekly grouped PRs (`.github/dependabot.yml`). CI tests them against the fixtures. |
| Links to official sources | A weekly link check opens an issue on dead links (`.github/workflows/links.yml`). |
| Model IDs and provider APIs | A monthly live smoke test (`.github/workflows/live-smoke.yml`). Needs `ANTHROPIC_API_KEY` / `OPENAI_API_KEY` as repo secrets and is skipped without them. |
| Ollama API | A weekly run against a real local model (`.github/workflows/ollama-smoke.yml`, `qwen3:1.7b` on the CI runner, no secrets). |
| New official sources | A quarterly review updates `docs/official-cookbooks.md`. |
| Security | CodeQL on every PR, OpenSSF Scorecard weekly, reporting via [SECURITY.md](SECURITY.md). |

## Changes

See [CHANGELOG.md](CHANGELOG.md).

## Status

| Part | Verified |
|------|----------|
| Python | fixture tests + offline wire tests for both providers |
| TypeScript | type-checked against the SDKs, fixture, wire and server tests |
| Angular | build + component tests |
| Java | compiled and tested in CI (fixtures, MCP over stdio) |
| C# | compiled and tested in CI (fixtures, MCP in-process) |
| Kotlin | compiled and tested in CI against the Java build (shared fixtures) |
