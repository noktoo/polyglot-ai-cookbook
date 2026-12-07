package cookbook;

import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.ObjectWriter;
import com.fasterxml.jackson.databind.SerializationFeature;
import com.fasterxml.jackson.databind.node.ObjectNode;
import com.sun.net.httpserver.HttpExchange;
import com.sun.net.httpserver.HttpServer;

import cookbook.blocks.Streaming;
import cookbook.workflows.Registry;

import java.io.IOException;
import java.io.OutputStream;
import java.io.UncheckedIOException;
import java.net.InetSocketAddress;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.concurrent.Executors;
import java.util.function.Consumer;
import java.util.function.Function;
import java.util.logging.Level;
import java.util.logging.Logger;
import java.util.regex.Matcher;
import java.util.regex.Pattern;

/**
 * HTTP contract for UI clients (docs/porting-guide.md, section 5), JDK HTTP server only.
 *
 * <pre>
 *   GET  /api/recipes
 *   POST /api/recipes/{id}/run     body: input JSON
 *   POST /api/recipes/{id}/stream  body: input JSON -> text/event-stream: "delta" {text}*, then "done" {result} or "error"
 *
 *   mvn -q compile exec:java -Dexec.args="serve"     (PORT, default 3000; LLM_PROVIDER=mock = demo mode without keys)
 * </pre>
 *
 * API keys stay on the server; the browser never talks to an LLM provider directly. Optional
 * hardening: API_TOKEN (Bearer token required) and RATE_LIMIT_PER_MINUTE (POSTs per client
 * address).
 */
public final class Server {
    private static final Logger LOG = Logger.getLogger(Server.class.getName());
    public static final int MAX_BODY_BYTES = 64 * 1024;

    /** Compact JSON on the wire, so the bytes match the other implementations. */
    private static final ObjectWriter WIRE =
            Recipe.JSON.writer().without(SerializationFeature.INDENT_OUTPUT);

    private static final Pattern RUN = Pattern.compile("^/api/recipes/([\\w-]+)/run$");
    private static final Pattern STREAM = Pattern.compile("^/api/recipes/([\\w-]+)/stream$");

    /** Recipes that can also stream their answer as text deltas. */
    @FunctionalInterface
    public interface StreamFn {
        void stream(LlmClient llm, JsonNode input, Consumer<String> onDelta);
    }

    public static final Map<String, StreamFn> STREAMS =
            Map.of(
                    "bb-08-streaming",
                    (llm, input, onDelta) ->
                            Streaming.stream(
                                    llm,
                                    new Streaming.Input(input.path("prompt").asText()),
                                    onDelta));

    private Server() {}

    /**
     * API_TOKEN and RATE_LIMIT_PER_MINUTE (0 = off): a fixed one-minute window per client address,
     * POSTs only.
     */
    public static final class Guard {
        private final byte[] expected;
        private final int perMinute;
        private final java.util.function.LongSupplier nowMillis;
        private final Map<String, long[]> windows = new java.util.HashMap<>();

        public Guard(String token, int perMinute, java.util.function.LongSupplier nowMillis) {
            this.expected =
                    token == null || token.isEmpty()
                            ? null
                            : ("Bearer " + token).getBytes(StandardCharsets.UTF_8);
            this.perMinute = perMinute;
            this.nowMillis = nowMillis;
        }

        public static Guard fromEnvironment() {
            String limit = System.getenv().getOrDefault("RATE_LIMIT_PER_MINUTE", "0");
            return new Guard(
                    System.getenv("API_TOKEN"),
                    limit.isEmpty() ? 0 : Integer.parseInt(limit),
                    System::currentTimeMillis);
        }

        /** null when allowed, else status, error and extra headers. */
        Denied check(HttpExchange exchange) {
            if (expected != null) {
                String given = exchange.getRequestHeaders().getFirst("authorization");
                byte[] bytes = (given == null ? "" : given).getBytes(StandardCharsets.UTF_8);
                if (!java.security.MessageDigest.isEqual(bytes, expected))
                    return new Denied(401, "unauthorized", Map.of("www-authenticate", "Bearer"));
            }
            if (perMinute > 0 && exchange.getRequestMethod().equals("POST")) {
                long now = nowMillis.getAsLong();
                long minute = Math.floorDiv(now, 60_000L);
                String client = exchange.getRemoteAddress().getAddress().getHostAddress();
                long count;
                synchronized (windows) {
                    long[] window = windows.get(client);
                    if (window == null || window[0] != minute) window = new long[] {minute, 0};
                    window[1]++;
                    windows.put(client, window);
                    count = window[1];
                }
                if (count > perMinute) {
                    long retryAfter =
                            Math.max(1, (long) Math.ceil(((minute + 1) * 60_000L - now) / 1000.0));
                    return new Denied(
                            429,
                            "rate limit exceeded",
                            Map.of("retry-after", String.valueOf(retryAfter)));
                }
            }
            return null;
        }
    }

    record Denied(int status, String error, Map<String, String> headers) {}

    public static boolean demoMode() {
        return "mock".equalsIgnoreCase(System.getenv().getOrDefault("LLM_PROVIDER", ""));
    }

    /** Demo mode: the recipe's first fixture, replayed. */
    public static LlmClient demoClient(String id) {
        return new MockLlmClient(
                new Recipe(Registry.recipePath(id)).cases().get(0).mock().deepCopy());
    }

    /**
     * GET / and GET /api: what this server is, so a browser opening the port sees more than "not
     * found".
     */
    public static Map<String, Object> apiInfo() {
        Map<String, Object> info = new LinkedHashMap<>();
        info.put("service", "polyglot-ai-cookbook");
        info.put(
                "endpoints",
                List.of(
                        "GET /api/recipes",
                        "POST /api/recipes/{id}/run",
                        "POST /api/recipes/{id}/stream"));
        info.put("demo_mode", demoMode());
        info.put("docs", "https://github.com/noktoo/polyglot-ai-cookbook");
        return info;
    }

    public static List<Map<String, Object>> listRecipes() {
        List<Map<String, Object>> out = new ArrayList<>();
        for (String id : Registry.WORKFLOWS.keySet()) {
            Recipe recipe = new Recipe(Registry.recipePath(id));
            String heading;
            try (var lines = Files.lines(recipe.root().resolve("README.md"))) {
                heading = lines.findFirst().orElse(id);
            } catch (IOException e) {
                throw new UncheckedIOException(e);
            }
            ObjectNode input = (ObjectNode) recipe.cases().get(0).input().deepCopy();
            // Evals default to their golden set; demo mode shows the fixture input its mock was
            // recorded for
            if (!demoMode()) {
                if (id.startsWith("eval-")) input = Recipe.JSON.createObjectNode();
                else input.remove("today");
            }
            Map<String, Object> entry = new LinkedHashMap<>();
            entry.put("id", id);
            entry.put("title", heading.replaceFirst("^#\\s*", ""));
            entry.put("input_example", input);
            entry.put("streams", STREAMS.containsKey(id));
            out.add(entry);
        }
        return out;
    }

    public static HttpServer create(String host, int port, Function<String, LlmClient> llmFactory)
            throws IOException {
        return create(host, port, llmFactory, Guard.fromEnvironment());
    }

    public static HttpServer create(
            String host, int port, Function<String, LlmClient> llmFactory, Guard guard)
            throws IOException {
        HttpServer server = HttpServer.create(new InetSocketAddress(host, port), 0);
        server.setExecutor(Executors.newVirtualThreadPerTaskExecutor());
        server.createContext(
                "/",
                exchange -> {
                    Denied denied = guard.check(exchange);
                    if (denied == null) {
                        handle(exchange, llmFactory);
                        return;
                    }
                    try (exchange) {
                        denied.headers().forEach((k, v) -> exchange.getResponseHeaders().set(k, v));
                        send(exchange, denied.status(), Map.of("error", denied.error()));
                    }
                });
        return server;
    }

    public static void main(String[] args) throws IOException {
        int port = Integer.parseInt(System.getenv().getOrDefault("PORT", "3000"));
        String host = System.getenv().getOrDefault("HOST", "127.0.0.1");
        HttpServer server =
                create(host, port, id -> demoMode() ? demoClient(id) : LlmClient.create());
        server.start();
        System.err.println(
                "cookbook API on http://localhost:" + port + (demoMode() ? " (demo mode)" : ""));
    }

    private static final class BadRequest extends RuntimeException {
        BadRequest(String message) {
            super(message);
        }
    }

    private static void handle(HttpExchange exchange, Function<String, LlmClient> llmFactory) {
        try (exchange) {
            String method = exchange.getRequestMethod();
            String path = exchange.getRequestURI().getPath();
            try {
                if (method.equals("GET") && (path.equals("/") || path.equals("/api"))) {
                    send(exchange, 200, apiInfo());
                    return;
                }
                if (method.equals("GET") && path.equals("/api/recipes")) {
                    send(exchange, 200, listRecipes());
                    return;
                }
                Matcher run = RUN.matcher(path);
                Matcher stream = STREAM.matcher(path);
                if (method.equals("POST") && run.matches()) {
                    String id = run.group(1);
                    JsonNode input = readJson(exchange);
                    Registry.Workflow workflow = Registry.WORKFLOWS.get(id);
                    if (workflow == null) {
                        send(exchange, 404, Map.of("error", "unknown recipe " + id));
                        return;
                    }
                    send(exchange, 200, workflow.run(llmFactory.apply(id), input));
                } else if (method.equals("POST") && stream.matches()) {
                    String id = stream.group(1);
                    JsonNode input = readJson(exchange);
                    StreamFn fn = STREAMS.get(id);
                    if (fn == null) {
                        send(exchange, 404, Map.of("error", "recipe " + id + " does not stream"));
                    } else if (!input.path("prompt").isTextual()) {
                        send(exchange, 400, Map.of("error", "prompt must be a string"));
                    } else {
                        sse(exchange, fn, llmFactory.apply(id), input);
                    }
                } else {
                    send(exchange, 404, Map.of("error", "not found"));
                }
            } catch (BadRequest e) {
                send(exchange, 400, Map.of("error", e.getMessage()));
            } catch (LlmException e) {
                LOG.log(Level.WARNING, "provider error", e);
                send(exchange, 502, Map.of("error", e.getMessage()));
            } catch (RuntimeException e) {
                LOG.log(Level.SEVERE, "internal error", e);
                send(exchange, 500, Map.of("error", "internal error"));
            }
        } catch (IOException e) {
            LOG.log(Level.FINE, "client went away", e);
        }
    }

    private static JsonNode readJson(HttpExchange exchange) throws IOException {
        String length = exchange.getRequestHeaders().getFirst("content-length");
        if (length != null && Long.parseLong(length) > MAX_BODY_BYTES)
            throw new BadRequest("request body too large");
        byte[] body = exchange.getRequestBody().readNBytes(MAX_BODY_BYTES + 1);
        if (body.length > MAX_BODY_BYTES) throw new BadRequest("request body too large");
        JsonNode parsed;
        try {
            parsed =
                    Recipe.JSON.readTree(
                            body.length == 0 ? "{}" : new String(body, StandardCharsets.UTF_8));
        } catch (IOException e) {
            throw new BadRequest("invalid JSON: " + e.getMessage());
        }
        if (parsed == null || !parsed.isObject())
            throw new BadRequest("body must be a JSON object");
        return parsed;
    }

    private static void send(HttpExchange exchange, int status, Object body) throws IOException {
        byte[] payload = WIRE.writeValueAsBytes(body);
        exchange.getResponseHeaders().set("content-type", "application/json; charset=utf-8");
        exchange.sendResponseHeaders(status, payload.length);
        exchange.getResponseBody().write(payload);
    }

    /**
     * Server-Sent Events. The headers go out with the first delta, so an error before it still gets
     * a normal status (502 / 500); afterwards it is sent as an "error" event. A client that
     * disconnects makes the next write fail, which ends the provider stream.
     */
    private static void sse(HttpExchange exchange, StreamFn fn, LlmClient llm, JsonNode input)
            throws IOException {
        List<String> parts = new ArrayList<>();
        OutputStream out = exchange.getResponseBody();
        Consumer<String> onDelta =
                delta -> {
                    try {
                        if (parts.isEmpty()) startStream(exchange);
                        parts.add(delta);
                        event(out, "delta", Map.of("text", delta));
                    } catch (IOException e) {
                        throw new UncheckedIOException(e);
                    }
                };
        try {
            fn.stream(llm, input, onDelta);
        } catch (UncheckedIOException e) {
            LOG.info("client disconnected, stream stopped");
            return;
        } catch (RuntimeException e) {
            if (parts.isEmpty()) throw e; // no headers sent yet: normal error status
            LOG.log(Level.WARNING, "stream error", e);
            event(
                    out,
                    "error",
                    Map.of("error", e instanceof LlmException ? e.getMessage() : "internal error"));
            return;
        }
        if (parts.isEmpty()) startStream(exchange);
        Map<String, Object> result = new LinkedHashMap<>();
        result.put("answer", String.join("", parts));
        result.put("chunks", parts.size());
        event(out, "done", Map.of("result", result));
    }

    private static void startStream(HttpExchange exchange) throws IOException {
        exchange.getResponseHeaders().set("content-type", "text/event-stream; charset=utf-8");
        exchange.getResponseHeaders().set("cache-control", "no-cache");
        exchange.getResponseHeaders().set("x-accel-buffering", "no");
        exchange.sendResponseHeaders(200, 0); // 0 = chunked, length unknown
    }

    private static void event(OutputStream out, String name, Object data) throws IOException {
        out.write(("event: " + name + "\ndata: ").getBytes(StandardCharsets.UTF_8));
        out.write(WIRE.writeValueAsBytes(data));
        out.write("\n\n".getBytes(StandardCharsets.UTF_8));
        out.flush();
    }
}
