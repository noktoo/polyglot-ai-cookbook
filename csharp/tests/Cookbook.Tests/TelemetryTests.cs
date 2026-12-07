// Usage capture, cost estimation and the listener hook.
using System.Net;
using System.Text;
using System.Text.Json;
using Cookbook;
using Xunit;

public class TelemetryTests
{
    private sealed class FakeOllama(string body) : HttpMessageHandler
    {
        protected override Task<HttpResponseMessage> SendAsync(HttpRequestMessage request, CancellationToken cancellationToken) =>
            Task.FromResult(new HttpResponseMessage(HttpStatusCode.OK) { Content = new StringContent(body, Encoding.UTF8, "application/json") });
    }

    private static readonly JsonElement Schema = JsonDocument.Parse(
        """{"type":"object","properties":{"ok":{"type":"boolean"}},"required":["ok"],"additionalProperties":false}""").RootElement;

    [Fact]
    public async Task RecordsUsageForAProviderCall()
    {
        var meter = new UsageMeter();
        Telemetry.AddListener(meter.Record);
        try
        {
            var fake = new FakeOllama("""{"model":"qwen3:8b","message":{"role":"assistant","content":"{\"ok\": true}"},"done":true,"done_reason":"stop","prompt_eval_count":120,"eval_count":30}""");
            await new OllamaLlmClient("qwen3:8b", "http://ollama.test", new HttpClient(fake)).CompleteJsonAsync("s", "u", "telemetry-probe", Schema);
        }
        finally
        {
            Telemetry.RemoveListener(meter.Record);
        }
        // Other test classes run in parallel and may record calls too: look only at this one
        var call = Assert.Single(meter.Calls, c => c.SchemaName == "telemetry-probe");
        Assert.Equal(("ollama", "qwen3:8b", "chat", "telemetry-probe", 120L, 30L, (string?)null),
            (call.Provider, call.Model, call.Operation, call.SchemaName, call.InputTokens, call.OutputTokens, call.Error));
        Assert.Equal(0.0, UsageMeter.CostUsd(call, UsageMeter.LoadPricing()));
    }

    [Fact]
    public void PricesKnownModelsWildcardsAndUnknownOnes()
    {
        var pricing = UsageMeter.LoadPricing();
        LlmCall Call(string provider, string model, long? tokens) => new(provider, model, "chat", null, tokens, tokens, 0, null);
        Assert.Equal((1200 * 2.0 + 1200 * 10.0) / 1_000_000, UsageMeter.CostUsd(Call("anthropic", "claude-sonnet-5-5", 1200), pricing)!.Value, 12);
        Assert.Equal(0.0, UsageMeter.CostUsd(Call("ollama", "anything", 5000), pricing));
        Assert.Null(UsageMeter.CostUsd(Call("openai", "some-future-model", 10), pricing));
        Assert.Null(UsageMeter.CostUsd(Call("openai", "gpt-5.4-mini", null), pricing));
    }

    [Fact]
    public void PricesCacheReadsAndWritesSeparately()
    {
        var pricing = UsageMeter.LoadPricing();
        // Anthropic: 100 uncached + 3000 read + 400 written = 3500 input tokens in total
        var anthropic = new LlmCall("anthropic", "claude-sonnet-5-5", "chat", null, 3500, 50, 0, null, 3000, 400);
        Assert.Equal((100 * 2.0 + 3000 * 0.1 + 400 * 2.5 + 50 * 10.0) / 1_000_000, UsageMeter.CostUsd(anthropic, pricing)!.Value, 12);
        // OpenAI: no write price in the table, reads at the cached-input price
        var openai = new LlmCall("openai", "gpt-5.4-mini", "chat", null, 10_000, 100, 0, null, 8_000);
        Assert.Equal((2_000 * 0.75 + 8_000 * 0.075 + 100 * 4.5) / 1_000_000, UsageMeter.CostUsd(openai, pricing)!.Value, 12);
    }

    [Fact]
    public void PricesBatchCallsWithTheBatchMultiplier()
    {
        var pricing = UsageMeter.LoadPricing();
        var normal = new LlmCall("anthropic", "claude-sonnet-5-5", "chat", "route", 1_000, 100, 0, null);
        var batch = normal with { SchemaName = "batch:route" };
        Assert.Equal(UsageMeter.CostUsd(normal, pricing)!.Value * 0.5, UsageMeter.CostUsd(batch, pricing)!.Value, 12);
    }
}
