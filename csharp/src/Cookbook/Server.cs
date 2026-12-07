// HTTP contract for UI clients (docs/porting-guide.md, section 5) with ASP.NET Core minimal APIs.
//   GET  /api/recipes
//   POST /api/recipes/{id}/run     body: input JSON
//   POST /api/recipes/{id}/stream  body: input JSON -> text/event-stream: "delta" {text}*, then "done" {result} or "error"
// dotnet run --project src/Cookbook -- serve            (PORT, default 3000; LLM_PROVIDER=mock = demo mode without keys)
// API keys stay on the server; the browser never talks to an LLM provider directly.
// Optional hardening: API_TOKEN (Bearer token required) and RATE_LIMIT_PER_MINUTE (POSTs per client address).
using System.Security.Cryptography;
using System.Text;
using System.Threading.RateLimiting;
using System.Text.Encodings.Web;
using System.Text.Json;
using System.Text.Json.Nodes;
using Cookbook.Workflows;
using Microsoft.AspNetCore.Builder;
using Microsoft.AspNetCore.Hosting;
using Microsoft.AspNetCore.Hosting.Server;
using Microsoft.AspNetCore.Hosting.Server.Features;
using Microsoft.AspNetCore.Http;
using Microsoft.AspNetCore.RateLimiting;
using Microsoft.Extensions.DependencyInjection;
using Microsoft.Extensions.Hosting;
using Microsoft.Extensions.Logging;

namespace Cookbook;

public sealed record RecipeInfo(string Id, string Title, JsonObject InputExample, bool Streams);

/// <summary>API_TOKEN and RATE_LIMIT_PER_MINUTE (0 = off; POSTs per client address and minute).</summary>
public sealed record ServerOptions(string? Token = null, int PerMinute = 0)
{
    public static ServerOptions FromEnvironment() => new(
        Environment.GetEnvironmentVariable("API_TOKEN") is { Length: > 0 } token ? token : null,
        int.TryParse(Environment.GetEnvironmentVariable("RATE_LIMIT_PER_MINUTE"), out var perMinute) ? perMinute : 0);
}

public static class Server
{
    public const int MaxBodyBytes = 64 * 1024;

    /// <summary>Compact, and without HTML-escaping, so the bytes match the other implementations.</summary>
    public static readonly JsonSerializerOptions Wire = new(Json.Options)
    {
        WriteIndented = false,
        Encoder = JavaScriptEncoder.UnsafeRelaxedJsonEscaping,
    };

    /// <summary>Recipes that can also stream their answer as text deltas.</summary>
    public static readonly IReadOnlyDictionary<string, Func<ILlmClient, JsonObject, CancellationToken, IAsyncEnumerable<string>>> Streams =
        new Dictionary<string, Func<ILlmClient, JsonObject, CancellationToken, IAsyncEnumerable<string>>>
        {
            ["bb-08-streaming"] = (llm, input, ct) =>
                Blocks.Streaming.Stream(llm, new Blocks.StreamingInput(input["prompt"]!.GetValue<string>()), ct),
        };

    public static bool DemoMode =>
        string.Equals(Environment.GetEnvironmentVariable("LLM_PROVIDER"), "mock", StringComparison.OrdinalIgnoreCase);

    /// <summary>Demo mode: the recipe's first fixture, replayed.</summary>
    public static ILlmClient DemoClient(string id) =>
        new MockLlmClient((JsonObject)new Recipe(Registry.RecipePath(id)).Cases()[0].Mock.DeepClone());

    /// <summary>GET / and GET /api: what this server is, so a browser opening the port sees more than "not found".</summary>
    public static object ApiInfo() => new
    {
        service = "polyglot-ai-cookbook",
        endpoints = new[] { "GET /api/recipes", "POST /api/recipes/{id}/run", "POST /api/recipes/{id}/stream" },
        demo_mode = DemoMode,
        docs = "https://github.com/noktoo/polyglot-ai-cookbook",
    };

    public static List<RecipeInfo> ListRecipes() => Registry.Workflows.Keys.Select(id =>
    {
        var recipe = new Recipe(Registry.RecipePath(id));
        var heading = File.ReadLines(Path.Combine(recipe.Root, "README.md")).FirstOrDefault() ?? id;
        var input = (JsonObject)recipe.Cases()[0].Input.DeepClone();
        // Evals default to their golden set; demo mode shows the fixture input its mock was recorded for
        if (!DemoMode)
        {
            if (id.StartsWith("eval-", StringComparison.Ordinal)) input = [];
            else input.Remove("today");
        }
        return new RecipeInfo(id, heading.TrimStart('#').Trim(), input, Streams.ContainsKey(id));
    }).ToList();

    public static WebApplication Build(Func<string, ILlmClient>? llmFactory = null, string? url = null, ServerOptions? options = null)
    {
        var factory = llmFactory ?? (id => DemoMode ? DemoClient(id) : LlmClients.Create());
        options ??= ServerOptions.FromEnvironment();
        var builder = WebApplication.CreateSlimBuilder();
        if (options.PerMinute > 0)
        {
            // ASP.NET Core's rate limiter: a fixed one-minute window per client address
            builder.Services.AddRateLimiter(limiter =>
            {
                limiter.RejectionStatusCode = 429;
                limiter.OnRejected = async (context, ct) =>
                {
                    if (context.Lease.TryGetMetadata(MetadataName.RetryAfter, out var retryAfter))
                        context.HttpContext.Response.Headers.RetryAfter = Math.Max(1, (int)Math.Ceiling(retryAfter.TotalSeconds)).ToString();
                    context.HttpContext.Response.ContentType = "application/json; charset=utf-8";
                    await context.HttpContext.Response.WriteAsync("""{"error":"rate limit exceeded"}""", ct);
                };
                limiter.AddPolicy("posts", http => RateLimitPartition.GetFixedWindowLimiter(
                    http.Connection.RemoteIpAddress?.ToString() ?? "?",
                    _ => new FixedWindowRateLimiterOptions { PermitLimit = options.PerMinute, Window = TimeSpan.FromMinutes(1), QueueLimit = 0 }));
            });
        }
        var host = Environment.GetEnvironmentVariable("HOST") ?? "127.0.0.1";
        builder.WebHost.UseUrls(url ?? $"http://{host}:{Environment.GetEnvironmentVariable("PORT") ?? "3000"}");
        builder.Logging.SetMinimumLevel(LogLevel.Warning);
        var app = builder.Build();
        if (options.Token is { } token)
        {
            var expected = Encoding.UTF8.GetBytes($"Bearer {token}");
            app.Use(async (ctx, next) =>
            {
                var given = Encoding.UTF8.GetBytes(ctx.Request.Headers.Authorization.ToString());
                if (!CryptographicOperations.FixedTimeEquals(given, expected))
                {
                    ctx.Response.StatusCode = 401;
                    ctx.Response.Headers.WWWAuthenticate = "Bearer";
                    ctx.Response.ContentType = "application/json; charset=utf-8";
                    await ctx.Response.WriteAsync("""{"error":"unauthorized"}""");
                    return;
                }
                await next(ctx);
            });
        }
        if (options.PerMinute > 0) app.UseRateLimiter();

        app.MapGet("/", () => Send(200, ApiInfo()));
        app.MapGet("/api", () => Send(200, ApiInfo()));
        app.MapGet("/api/recipes", () => Send(200, ListRecipes()));
        var run = app.MapPost("/api/recipes/{id}/run", (HttpContext ctx, string id) => Guarded(ctx, async () =>
        {
            var input = await ReadJsonAsync(ctx.Request);
            if (!Registry.Workflows.TryGetValue(id, out var workflow)) return Send(404, new { error = $"unknown recipe {id}" });
            var result = await workflow(factory(id), input, ctx.RequestAborted);
            return Results.Text(result?.ToJsonString(Wire) ?? "null", "application/json; charset=utf-8", statusCode: 200);
        }));
        var streamRoute = app.MapPost("/api/recipes/{id}/stream", (HttpContext ctx, string id) => Guarded(ctx, async () =>
        {
            var input = await ReadJsonAsync(ctx.Request);
            if (!Streams.TryGetValue(id, out var stream)) return Send(404, new { error = $"recipe {id} does not stream" });
            if (input["prompt"] is not JsonValue prompt || prompt.GetValueKind() != JsonValueKind.String)
                return Send(400, new { error = "prompt must be a string" });
            return await SseAsync(ctx, stream(factory(id), input, ctx.RequestAborted));
        }));
        if (options.PerMinute > 0)
        {
            run.RequireRateLimiting("posts");
            streamRoute.RequireRateLimiting("posts");
        }
        app.MapFallback(() => Send(404, new { error = "not found" }));
        return app;
    }

    public static async Task RunAsync()
    {
        var app = Build();
        await app.StartAsync();
        var address = app.Services.GetRequiredService<IServer>().Features.Get<IServerAddressesFeature>()!.Addresses.First();
        Console.Error.WriteLine($"cookbook API on {address}{(DemoMode ? " (demo mode)" : "")}");
        await app.WaitForShutdownAsync();
    }

    private static IResult Send(int status, object body) =>
        Results.Text(JsonSerializer.Serialize(body, Wire), "application/json; charset=utf-8", statusCode: status);

    private sealed class BadRequestException(string message) : Exception(message);

    private static async Task<IResult> Guarded(HttpContext ctx, Func<Task<IResult>> handler)
    {
        try
        {
            return await handler();
        }
        catch (BadRequestException e)
        {
            return Send(400, new { error = e.Message });
        }
        catch (LlmException e)
        {
            ctx.RequestServices.GetRequiredService<ILoggerFactory>().CreateLogger("Cookbook.Server").LogError(e, "provider error");
            return Send(502, new { error = e.Message });
        }
        catch (Exception e) when (e is not OperationCanceledException)
        {
            ctx.RequestServices.GetRequiredService<ILoggerFactory>().CreateLogger("Cookbook.Server").LogError(e, "internal error");
            return Send(500, new { error = "internal error" });
        }
    }

    private static async Task<JsonObject> ReadJsonAsync(HttpRequest request)
    {
        if (request.ContentLength > MaxBodyBytes) throw new BadRequestException("request body too large");
        using var buffer = new MemoryStream();
        var chunk = new byte[8192];
        int read;
        while ((read = await request.Body.ReadAsync(chunk)) > 0)
        {
            buffer.Write(chunk, 0, read);
            if (buffer.Length > MaxBodyBytes) throw new BadRequestException("request body too large");
        }
        var text = Encoding.UTF8.GetString(buffer.ToArray());
        JsonNode? parsed;
        try
        {
            parsed = JsonNode.Parse(text.Length == 0 ? "{}" : text);
        }
        catch (JsonException e)
        {
            throw new BadRequestException($"invalid JSON: {e.Message}");
        }
        return parsed as JsonObject ?? throw new BadRequestException("body must be a JSON object");
    }

    /// <summary>Server-Sent Events. An error before the first delta still gets a normal status; afterwards an "error" event.</summary>
    private static async Task<IResult> SseAsync(HttpContext ctx, IAsyncEnumerable<string> deltas)
    {
        await using var iterator = deltas.GetAsyncEnumerator(ctx.RequestAborted);
        var more = await iterator.MoveNextAsync(); // throws to Guarded: 502 / 500 with a JSON body
        var response = ctx.Response;
        response.StatusCode = 200;
        response.ContentType = "text/event-stream; charset=utf-8";
        response.Headers.CacheControl = "no-cache";
        response.Headers["X-Accel-Buffering"] = "no";

        async Task Event(string name, object data)
        {
            await response.WriteAsync($"event: {name}\ndata: {JsonSerializer.Serialize(data, Wire)}\n\n", ctx.RequestAborted);
            await response.Body.FlushAsync(ctx.RequestAborted);
        }

        var parts = new List<string>();
        try
        {
            while (more)
            {
                parts.Add(iterator.Current);
                await Event("delta", new { text = iterator.Current });
                more = await iterator.MoveNextAsync();
            }
            await Event("done", new { result = new { answer = string.Concat(parts), chunks = parts.Count } });
        }
        catch (OperationCanceledException) when (ctx.RequestAborted.IsCancellationRequested)
        {
            // client disconnected: disposing the iterator ends the provider stream
        }
        catch (Exception e)
        {
            await Event("error", new { error = e is LlmException ? e.Message : "internal error" });
        }
        return Results.Empty;
    }
}
