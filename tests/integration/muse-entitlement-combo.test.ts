import assert from "node:assert/strict";
import test from "node:test";
import { createChatPipelineHarness } from "./_chatPipelineHarness.ts";

const harness = await createChatPipelineHarness("muse-entitlement-combo");
const db = await import("../../src/lib/db/providers.ts");
const { isModelLocked } = await import("../../open-sse/services/accountFallback.ts");
const model = "muse-spark-1.3-contributor";
test.after(() => harness.cleanup());

test("priority combo can use a sibling after a client-entitlement denial without locking the account or model", async () => {
  await harness.resetStorage();
  await harness.settingsDb.updateSettings({
    modelLockout: { enabled: true, errorCodes: [403], baseCooldownMs: 120000 },
  });
  const connection = await db.createProviderConnection({
    provider: "muse-code", authType: "oauth", name: "synthetic-combo",
    accessToken: "synthetic-key", expiresAt: new Date(Date.now() + 86400000).toISOString(),
    isActive: true, testStatus: "active",
  });
  await harness.seedConnection("openai", { apiKey: "synthetic-openai-key" });
  await harness.combosDb.createCombo({ name: "muse-entitlement-combo", strategy: "priority",
    config: { maxRetries: 0, retryDelayMs: 0 }, models: [`muse-code/${model}`, "openai/gpt-4o-mini"] });
  const calls: string[] = [];
  globalThis.fetch = async (url) => {
    calls.push(String(url));
    if (calls.length === 1) return new Response(JSON.stringify({ error: {
      code: "client_attestation_denied", type: "permission_error", message: "Client attestation denied",
    } }), { status: 403, headers: { "content-type": "application/json", "retry-after": "60" } });
    assert.equal(calls.length, 2);
    return harness.buildOpenAIResponse("sibling success");
  };
  const response = await harness.handleChat(harness.buildRequest({ body: {
    model: "muse-entitlement-combo", stream: false,
    messages: [{ role: "user", content: "synthetic combo" }],
  } }));
  const body = await response.text();
  assert.equal(response.status, 200, body);
  assert.match(body, /sibling success/);
  assert.equal(calls.length, 2);
  assert.equal(isModelLocked("muse-code", String(connection.id), model), false);
  const after = await db.getProviderConnectionById(String(connection.id));
  assert.equal(after.isActive, true);
  assert.equal(after.testStatus, "active");
});
