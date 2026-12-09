import assert from "node:assert/strict";
import test from "node:test";
import { createChatPipelineHarness } from "./_chatPipelineHarness.ts";

const harness = await createChatPipelineHarness("muse-entitlement-sibling");
const db = await import("../../src/lib/db/providers.ts");
const { isModelLocked } = await import("../../open-sse/services/accountFallback.ts");
const model = "muse-spark-1.3-contributor";
test.after(() => harness.cleanup());

test("priority combo keeps a different Muse model on the same account eligible", async () => {
  await harness.resetStorage();
  await harness.settingsDb.updateSettings({ modelLockout: { enabled: true, errorCodes: [403], baseCooldownMs: 120000 } });
  const connection = await db.createProviderConnection({
    provider: "muse-code", authType: "oauth", name: "synthetic-combo-same-account",
    accessToken: "synthetic-key", expiresAt: new Date(Date.now() + 86400000).toISOString(),
    isActive: true, testStatus: "active",
  });
  await harness.combosDb.createCombo({ name: "muse-entitlement-sibling", strategy: "priority",
    config: { maxRetries: 0, retryDelayMs: 0, hedging: false, zeroLatencyOptimizationsEnabled: false }, models: [`muse-code/${model}`, "muse-code/muse-spark-1.2-contributor"] });
  let calls = 0;
  globalThis.fetch = async (_url, init) => {
    calls++;
    if (calls === 1) return new Response(JSON.stringify({ error: {
      code: "client_attestation_denied", type: "permission_error", message: "Client attestation denied",
    } }), { status: 403, headers: { "content-type": "application/json" } });
    assert.equal(calls, 2);
    assert.equal(new Headers(init?.headers).get("authorization"), "Bearer synthetic-key");
    return new Response(JSON.stringify({ id: "resp_combo", object: "response", status: "completed",
      output: [{ type: "message", role: "assistant", content: [{ type: "output_text", text: "same account sibling success" }] }] }),
      { headers: { "content-type": "application/json" } });
  };
  const response = await harness.handleChat(harness.buildRequest({ body: {
    model: "muse-entitlement-sibling", stream: false,
    messages: [{ role: "user", content: "synthetic combo sibling" }],
  } }));
  const body = await response.text();
  assert.equal(response.status, 200, body);
  assert.match(body, /same account sibling success/);
  assert.equal(calls, 2);
  assert.equal(isModelLocked("muse-code", String(connection.id), model), false);
});
