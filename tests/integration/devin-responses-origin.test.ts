import assert from "node:assert/strict";
import path from "node:path";
import test from "node:test";
import { createChatPipelineHarness } from "./_chatPipelineHarness.ts";

const h = await createChatPipelineHarness("devin-responses-origin");
const { POST } = await import("../../src/app/api/v1/responses/route.ts");
const { DevinCliExecutor } = await import("../../open-sse/executors/devin-cli.ts");
const providers = await import("../../src/lib/db/providers.ts");
const originalExecute = DevinCliExecutor.prototype.execute;
const originalBin = process.env.CLI_DEVIN_BIN;
process.env.CLI_DEVIN_BIN = path.join(h.TEST_DATA_DIR, "missing-devin");
test.after(async () => {
  DevinCliExecutor.prototype.execute = originalExecute;
  if (originalBin === undefined) delete process.env.CLI_DEVIN_BIN;
  else process.env.CLI_DEVIN_BIN = originalBin;
  await h.cleanup();
});

for (const stream of [false, true]) {
  test(`responses priority combo keeps both Devin accounts healthy and uses one alternate (stream=${stream})`, async () => {
    await h.resetStorage();
    await h.seedConnection("devin-cli", { name: "fixture-a" });
    await h.seedConnection("devin-cli", { name: "fixture-b" });
    await h.seedConnection("openai", { name: "fixture-openai" });
    const model = `devin-responses-${stream}`;
    await h.combosDb.createCombo({ name: model, strategy: "priority", config: { maxRetries: 0, maxSetRetries: 0, retryDelayMs: 0, fallbackDelayMs: 0 }, models: ["devin-cli/swe-1-7", "devin-cli/swe-1-6", "openai/gpt-4o-mini"] });
    const before = await providers.getProviderConnections({ provider: "devin-cli" });
    let attempted = 0;
    DevinCliExecutor.prototype.execute = async function (...args) { attempted++; return originalExecute.apply(this, args); };
    let alternate = 0;
    globalThis.fetch = async () => {
      alternate++;
      if (!stream) return h.buildOpenAIResponse("healthy alternate");
      return new Response('data: {"id":"chatcmpl-test","object":"chat.completion.chunk","choices":[{"index":0,"delta":{"role":"assistant","content":"healthy alternate"},"finish_reason":null}]}\n\ndata: {"id":"chatcmpl-test","object":"chat.completion.chunk","choices":[{"index":0,"delta":{},"finish_reason":"stop"}]}\n\ndata: [DONE]\n\n', { headers: { "Content-Type": "text/event-stream" } });
    };
    const response = await POST(h.buildRequest({ url: "http://localhost/v1/responses", body: { model, stream, input: "offline fixture" } }));
    const output = await response.text();
    assert.equal(response.status, 200, output);
    assert.match(output, /healthy alternate/);
    assert.equal(attempted, 1);
    assert.equal(alternate, 1);
    const after = await providers.getProviderConnections({ provider: "devin-cli" });
    assert.deepEqual(after, before, "every Devin account field must remain unchanged");
    DevinCliExecutor.prototype.execute = originalExecute;
  });
}
