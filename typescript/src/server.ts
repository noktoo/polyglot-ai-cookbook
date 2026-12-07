// HTTP contract for UI clients (see docs/porting-guide.md, section 5).
//   GET  /api/recipes
//   POST /api/recipes/{id}/run   body: input JSON
//   POST /api/recipes/{id}/stream body: input JSON -> text/event-stream: "delta" {text}*, then "done" {result} or "error" {error}
// API keys stay on the server; the browser never talks to an LLM provider directly.
// LLM_PROVIDER=mock is a demo mode without keys: every recipe replays the mock of its first fixture.
// Optional hardening: API_TOKEN (Bearer token required) and RATE_LIMIT_PER_MINUTE (POSTs per client address).
import { timingSafeEqual } from "node:crypto";
import { createServer, type IncomingMessage, type ServerResponse } from "node:http";
import { readFileSync } from "node:fs";
import { join } from "node:path";
import { Recipe, type Json } from "./assets.js";
import { createClient, LlmError, MockClient, type LlmClient } from "./llm.js";
import { STREAMS, WORKFLOWS, recipePath, runWorkflow } from "./workflows/index.js";

const MAX_BODY_BYTES = 64 * 1024;

export const demoMode = () => (process.env.LLM_PROVIDER ?? "").toLowerCase() === "mock";

/** Demo mode: the recipe's first fixture, replayed. */
export const demoClient = (id: string): LlmClient => new MockClient(new Recipe(recipePath(id)).cases()[0]!.mock);

/** GET / and GET /api: what this server is, so a browser opening the port sees more than "not found". */
export const apiInfo = () => ({
  service: "polyglot-ai-cookbook",
  endpoints: ["GET /api/recipes", "POST /api/recipes/{id}/run", "POST /api/recipes/{id}/stream"],
  demo_mode: demoMode(),
  docs: "https://github.com/noktoo/polyglot-ai-cookbook",
});

export function listRecipes(): Json[] {
  return Object.keys(WORKFLOWS).map((id) => {
    const recipe = new Recipe(recipePath(id));
    const heading = readFileSync(join(recipe.root, "README.md"), "utf-8").split("\n")[0] ?? id;
    const { today: _today, ...example } = recipe.cases()[0]!.input;
    // Evals default to their golden set; demo mode shows the fixture input its mock was recorded for
    const input_example = demoMode() ? recipe.cases()[0]!.input : id.startsWith("eval-") ? {} : example;
    return { id, title: heading.replace(/^#\s*/, ""), input_example, streams: id in STREAMS };
  });
}

/** Streams the recipe's deltas as Server-Sent Events. Stops the upstream call when the client disconnects. */
async function sendStream(res: ServerResponse, deltas: AsyncIterable<string>): Promise<void> {
  const iterator = deltas[Symbol.asyncIterator]();
  let closed = false;
  res.on("close", () => {
    if (res.writableFinished) return;
    closed = true;
    void iterator.return?.();
  });
  const event = (name: string, data: unknown) => res.write(`event: ${name}\ndata: ${JSON.stringify(data)}\n\n`);
  const first = await iterator.next(); // an error before the first delta still gets a normal HTTP status
  res.writeHead(200, {
    "content-type": "text/event-stream; charset=utf-8",
    "cache-control": "no-cache",
    "x-accel-buffering": "no",
  });
  const parts: string[] = [];
  try {
    for (let step = first; !step.done && !closed; step = await iterator.next()) {
      parts.push(step.value);
      event("delta", { text: step.value });
    }
    if (!closed) event("done", { result: { answer: parts.join(""), chunks: parts.length } });
  } catch (error) {
    console.error(error);
    event("error", { error: error instanceof LlmError ? error.message : "internal error" });
  }
  res.end();
}

function send(res: ServerResponse, status: number, body: unknown): void {
  res.writeHead(status, { "content-type": "application/json; charset=utf-8" });
  res.end(JSON.stringify(body));
}

async function readJson(req: IncomingMessage): Promise<Json> {
  let size = 0;
  const chunks: Buffer[] = [];
  for await (const chunk of req) {
    size += (chunk as Buffer).length;
    if (size > MAX_BODY_BYTES) throw new SyntaxError("request body too large");
    chunks.push(chunk as Buffer);
  }
  const parsed: unknown = JSON.parse(Buffer.concat(chunks).toString("utf-8") || "{}");
  if (typeof parsed !== "object" || parsed === null || Array.isArray(parsed))
    throw new SyntaxError("body must be a JSON object");
  return parsed as Json;
}

export interface GuardOptions {
  token?: string;
  perMinute?: number;
  now?: () => number;
}

interface Denied {
  status: number;
  error: string;
  headers: Record<string, string>;
}

/** API_TOKEN and RATE_LIMIT_PER_MINUTE (0 = off): a fixed one-minute window per client address, POSTs only. */
export function makeGuard({
  token = process.env.API_TOKEN || undefined,
  perMinute = Number(process.env.RATE_LIMIT_PER_MINUTE ?? 0),
  now = Date.now,
}: GuardOptions = {}) {
  const windows = new Map<string, { minute: number; count: number }>();
  const expected = token ? Buffer.from(`Bearer ${token}`) : null;
  return (req: IncomingMessage): Denied | null => {
    if (expected) {
      const given = Buffer.from(req.headers.authorization ?? "");
      if (given.length !== expected.length || !timingSafeEqual(given, expected)) {
        return { status: 401, error: "unauthorized", headers: { "www-authenticate": "Bearer" } };
      }
    }
    if (perMinute > 0 && req.method === "POST") {
      const ms = now();
      const minute = Math.floor(ms / 60_000);
      const key = req.socket.remoteAddress ?? "?";
      const entry = windows.get(key);
      const current = entry && entry.minute === minute ? entry : { minute, count: 0 };
      current.count++;
      windows.set(key, current);
      if (current.count > perMinute) {
        const retryAfter = Math.max(1, Math.ceil((minute + 1) * 60 - ms / 1000));
        return { status: 429, error: "rate limit exceeded", headers: { "retry-after": String(retryAfter) } };
      }
    }
    return null;
  };
}

export function createApp(
  llmFactory: (id: string) => LlmClient = (id) => (demoMode() ? demoClient(id) : createClient()),
  guardOptions: GuardOptions = {},
) {
  const guard = makeGuard(guardOptions);
  return createServer(async (req, res) => {
    try {
      const denied = guard(req);
      if (denied) {
        res.writeHead(denied.status, { "content-type": "application/json; charset=utf-8", ...denied.headers });
        return res.end(JSON.stringify({ error: denied.error }));
      }
      const url = new URL(req.url ?? "/", "http://localhost");
      if (req.method === "GET" && (url.pathname === "/" || url.pathname === "/api")) return send(res, 200, apiInfo());
      if (req.method === "GET" && url.pathname === "/api/recipes") return send(res, 200, listRecipes());

      const match = /^\/api\/recipes\/([\w-]+)\/run$/.exec(url.pathname);
      if (req.method === "POST" && match) {
        const id = match[1]!;
        if (!(id in WORKFLOWS)) return send(res, 404, { error: `unknown recipe ${id}` });
        const input = await readJson(req);
        return send(res, 200, await runWorkflow(id, llmFactory(id), input));
      }
      const streamMatch = /^\/api\/recipes\/([\w-]+)\/stream$/.exec(url.pathname);
      if (req.method === "POST" && streamMatch) {
        const stream = STREAMS[streamMatch[1]!];
        if (!stream) return send(res, 404, { error: `recipe ${streamMatch[1]} does not stream` });
        const input = await readJson(req);
        if (typeof input.prompt !== "string") return send(res, 400, { error: "prompt must be a string" });
        return await sendStream(res, stream(llmFactory(streamMatch[1]!), input as never));
      }
      send(res, 404, { error: "not found" });
    } catch (error) {
      console.error(error);
      if (error instanceof SyntaxError) return send(res, 400, { error: error.message });
      if (error instanceof LlmError) return send(res, 502, { error: error.message });
      send(res, 500, { error: "internal error" });
    }
  });
}

if (import.meta.url === `file://${process.argv[1]}`) {
  const port = Number(process.env.PORT ?? 3000);
  createApp().listen(port, () => console.info(`cookbook API on http://localhost:${port}`));
}
