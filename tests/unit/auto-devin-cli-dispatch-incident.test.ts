import assert from "node:assert/strict";
import fs from "node:fs";
import os from "node:os";
import path from "node:path";
import test from "node:test";

const dir = fs.mkdtempSync(path.join(os.tmpdir(), "auto-devin-dispatch-"));
process.env.DATA_DIR = dir;
process.env.CLI_DEVIN_BIN = path.join(dir, "missing-devin");
process.env.DISABLE_SQLITE_AUTO_BACKUP = "true";
const originalFetch = globalThis.fetch;
globalThis.fetch = async () => { throw new Error("fixture forbids network"); };
const core = await import("../../src/lib/db/core.ts");
const providers = await import("../../src/lib/db/providers.ts");
const settings = await import("../../src/lib/db/settings.ts");
const catalog = await import("../../open-sse/services/autoCombo/builtinCatalog.ts");
const { handleComboChat } = await import("../../open-sse/services/combo.ts");
const { DevinCliExecutor } = await import("../../open-sse/executors/devin-cli.ts");
const { parseNonStreamingResponseBody } = await import("../../open-sse/handlers/chatCore/nonStreamingResponseParse.ts");
const { MAX_GLOBAL_ATTEMPTS } = await import("../../open-sse/services/combo/comboPredicates.ts");

test.after(() => { core.resetDbInstance(); globalThis.fetch = originalFetch; });
const log = { info(...args: unknown[]) { console.log(...args); }, warn(...args: unknown[]) { console.log(...args); }, error(...args: unknown[]) { console.log(...args); }, debug(...args: unknown[]) { console.log(...args); } };
for (const stream of [false, true]) {
  test(`native auto/coding candidate dispatch reaches healthy alternate with missing Devin, stream=${stream}`, async () => {
    await settings.updateSettings({ excludeTosAvoid: false });
    await providers.createProviderConnection({ provider: "devin-cli", authType: "apikey", apiKey: "synthetic", name: `devin-${stream}` });
    await providers.createProviderConnection({ provider: "openai", authType: "apikey", apiKey: "synthetic", name: `openai-${stream}` });
    const generated = await catalog.createBuiltinAutoCombo("auto/coding", "coding");
    const devins = generated.models.filter((m) => m.providerId === "devin-cli").slice(0, 27);
    const alternate = generated.models.find((m) => m.providerId === "openai");
    assert.ok(alternate, "materialized healthy alternate");
    assert.equal(devins.length, 27, `materialized Devin count: ${devins.length}`);
    assert.equal(MAX_GLOBAL_ATTEMPTS, 30);
    // Use the materialized targets but isolate the failure ordering observed in the incident.
    const combo = { ...generated, strategy: "auto", models: [...devins, alternate], config: { maxRetries: 0, maxSetRetries: 0, fallbackDelayMs: 0, retryDelayMs: 0 } };
    let devinCalls = 0;
    let healthyCalls = 0;
    const response = await handleComboChat({ body: { stream, messages: [{ role: "user", content: "synthetic" }] }, combo, log, settings: { resilienceSettings: { providerCooldown: { enabled: false } } }, allCombos: null,
      handleSingleModel: async (_body, model) => {
        if (!model.startsWith("dv/") && !model.startsWith("devin-cli/")) { healthyCalls++; return Response.json({ choices: [{ message: { content: "healthy" } }] }); }
        devinCalls++;
        const result = await new DevinCliExecutor().execute({ model, body: { messages: [{ role: "user", content: "synthetic" }] }, stream, credentials: {}, signal: undefined, log });
        const parsed = await parseNonStreamingResponseBody({ providerResponse: result.response, upstreamStream: true, providerHeaders: result.headers, finalBody: {}, targetFormat: "openai", model, log });
        assert.equal(parsed.kind, "invalid_sse");
        return Response.json({ error: { message: parsed.kind === "invalid_sse" ? parsed.message : "unexpected" } }, { status: 502 });
      }
    });
    assert.equal(response.status, 200);
    assert.equal(healthyCalls, 1);
    assert.equal(devinCalls, 0, `missing runtime produced ${devinCalls} dispatches`);
  });
}
