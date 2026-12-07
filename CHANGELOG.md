# Changelog

Notable changes per release. Every change lands as a pull request with green CI in all languages; see the PR for details.

Every PR adds a line under **Unreleased**. On release the section is renamed to the version and date, and its highlights go into the GitHub release notes.

## Unreleased

- Changelog: an Unreleased section that every PR updates
- README: Kotlin column in the recipe tables (native ports and recipes run through the Java implementation)
- Dependencies: Anthropic .NET SDK 13.15.0, OpenTelemetry API (Java) 1.68.0, Kotlin 2.4.21, kotlinx-coroutines 1.11.0
- Open in GitHub Codespaces: devcontainer that starts the demo stack and opens the UI
- All servers answer `GET /` and `GET /api` with a short service description instead of 404
- Kotlin: ktlint in CI (`kotlin/scripts/lint.sh`)
- Cost: batch calls are priced with `batch_multiplier` from `pricing.json` (0.5 for Anthropic and OpenAI)
- Security: CodeQL for all languages and GitHub Actions, OpenSSF Scorecard, `SECURITY.md`

## 0.2.0 (2026-12-01)

Recipes and patterns
- Untrusted content: prompt-injection defence in layers (patterns, LLM screen, escaped data tags, no tools, output guard) (#29)
- Eval: agent trajectory, scoring how the agent harness reached its result (#31)
- Batch APIs (Anthropic Message Batches, OpenAI Batch) via `completeJsonBatch`; batch mode for the routing eval (#33)
- Streaming: `streamText` in all clients, building block 08, Server-Sent Events (#21)
- Web research: handbook plus web search and fetch with a domain allowlist and checked citations (#18)
- Agents: harness and multi-agent orchestration with code-enforced policies (#17)
- Hybrid retrieval (BM25, embeddings, RRF, reranking) and a retrieval-quality eval (#16)
- Agentic RAG with plain file tools and verified citations (#11)

Platform
- HTTP server in every language with the same contract, demo mode (`LLM_PROVIDER=mock`) and a language-neutral contract test (#30)
- Optional bearer token (`API_TOKEN`) and rate limit (`RATE_LIMIT_PER_MINUTE`) for all servers
- Prompt caching with cache-aware usage and cost (#27)
- Usage, cost and OpenTelemetry GenAI tracing (#19)
- Ollama as a third provider (#13)
- Kotlin examples on top of the Java implementation (#22)
- docker compose stack with optional local Ollama (#28)
- Angular: live streaming view and result views for answers, citations, rankings, metrics, tool calls and quarantined sources

Engineering
- Lint and format checks in CI for every language (#26)

## 0.1.0

- Workflow recipes 01–05, the building blocks, MCP support server and agent, evals, ADRs, best practices, Angular UI and the TypeScript server (#1–#10)
