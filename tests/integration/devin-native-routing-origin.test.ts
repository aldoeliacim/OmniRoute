import assert from "node:assert/strict";
import path from "node:path";
import test from "node:test";
import { createChatPipelineHarness } from "./_chatPipelineHarness.ts";

const harness = await createChatPipelineHarness("devin-native-routing-origin");
const { DevinCliExecutor } = await import("../../open-sse/executors/devin-cli.ts");
const providers = await import("../../src/lib/db/providers.ts");
const originalExecute = DevinCliExecutor.prototype.execute;
const originalBin = process.env.CLI_DEVIN_BIN;
process.env.CLI_DEVIN_BIN = path.join(process.env.DATA_DIR!, "missing-devin");

test.after(async () => {
  DevinCliExecutor.prototype.execute = originalExecute;
  if (originalBin === undefined) delete process.env.CLI_DEVIN_BIN;
  else process.env.CLI_DEVIN_BIN = originalBin;
  await harness.cleanup();
});

for (const stream of [false, true]) {
  test(`real account and combo routing: missing executable is attempted once (stream=${stream})`, async () => {
    await harness.resetStorage();
    const first = await harness.seedConnection("devin-cli", { name: "synthetic-devin-a" });
    const second = await harness.seedConnection("devin-cli", { name: "synthetic-devin-b" });
    await harness.seedConnection("openai", { name: "synthetic-alternate" });
    await harness.combosDb.createCombo({
      name: `devin-origin-${stream}`,
      strategy: "priority",
      config: { maxRetries: 0, maxSetRetries: 0, retryDelayMs: 0, fallbackDelayMs: 0 },
      models: ["devin-cli/swe-1-7", "devin-cli/swe-1-6", "openai/gpt-4o-mini"],
    });
    const before = await providers.getProviderConnections({ provider: "devin-cli" });
    let spawns = 0;
    DevinCliExecutor.prototype.execute = async function (...args) {
      spawns++;
      return originalExecute.apply(this, args);
    };
    let alternates = 0;
    globalThis.fetch = async () => {
      alternates++;
      if (!stream) return harness.buildOpenAIResponse("healthy alternate");
      return new Response('data: {"id":"chatcmpl-test","object":"chat.completion.chunk","choices":[{"index":0,"delta":{"role":"assistant","content":"healthy alternate"},"finish_reason":null}]}\n\ndata: {"id":"chatcmpl-test","object":"chat.completion.chunk","choices":[{"index":0,"delta":{},"finish_reason":"stop"}]}\n\ndata: [DONE]\n\n', { headers: { "Content-Type": "text/event-stream" } });
    };
    const response = await harness.handleChat(harness.buildRequest({ body: {
      model: `devin-origin-${stream}`, stream, messages: [{ role: "user", content: "offline fixture" }],
    }}));
    const output = await response.text();
    assert.equal(response.status, 200, output);
    assert.match(output, /healthy alternate/);
    assert.equal(spawns, 1, "a missing local executable must not be retried per account or sibling model");
    assert.equal(alternates, 1);
    const after = await providers.getProviderConnections({ provider: "devin-cli" });
    for (const conn of [first, second]) {
      const fields = (rows: typeof after) => {
        const row = rows.find((item) => item.id === conn.id);
        assert.ok(row);
        return [row.isActive, row.testStatus, row.rateLimitedUntil, row.lastError];
      };
      assert.deepEqual(fields(after), fields(before), "local runtime absence must not penalize an account");
    }
    DevinCliExecutor.prototype.execute = originalExecute;
  });
}
