import assert from "node:assert/strict";
import test from "node:test";

import { createChatPipelineHarness } from "../integration/_chatPipelineHarness.ts";

const h = await createChatPipelineHarness("muse-entitlement-direct");
const providersDb = await import("../../src/lib/db/providers.ts");

const UPSTREAM_MESSAGE =
  "This API key is billed to a Muse Code subscription. Muse Code subscriptions cover requests from the Muse Code client only. Use it in Muse Code, or use a pay-as-you-go API key for other clients.";
const originalFetch = globalThis.fetch;

async function seedMuse(name: string, apiKey: string, priority: number) {
  const connection = await providersDb.createProviderConnection({
    provider: "muse-code",
    authType: "apikey",
    name,
    apiKey,
    isActive: true,
    testStatus: "active",
    priority,
    providerSpecificData: { baseUrl: "https://muse.test/v1" },
  });
  assert.ok(connection?.id);
  return String(connection.id);
}

test.beforeEach(async () => {
  await h.resetStorage();
  h.BaseExecutor.RETRY_CONFIG.maxAttempts = 1;
  h.BaseExecutor.RETRY_CONFIG.delayMs = 0;
  await h.settingsDb.updateSettings({ requestRetry: 0, maxRetryIntervalSec: 0 });
});

test.afterEach(async () => {
  globalThis.fetch = originalFetch;
  await h.resetStorage();
});

test.after(async () => {
  await h.cleanup();
});

for (const stream of [false, true]) {
  test(`handleChat ${stream ? "stream" : "nonstream"} returns the structured Muse entitlement refusal`, async () => {
    await seedMuse("selected", "muse-selected", 1);
    const requests: string[] = [];
    globalThis.fetch = async (_input, init?: RequestInit) => {
      requests.push(new Headers(init?.headers).get("authorization") || "");
      return new Response(JSON.stringify({ error: { message: UPSTREAM_MESSAGE } }), {
        status: 403,
        headers: { "content-type": "application/json" },
      });
    };

    const response = await h.handleChat(
      h.buildRequest({
        body: {
          model: "muse-code/muse-spark-1.3",
          stream,
          messages: [{ role: "user", content: "hello" }],
        },
      })
    );
    const text = await response.text();
    assert.equal(response.status, 403);
    assert.equal(requests.length, 1);
    assert.match(text, /"type":"permission_error"/, text);
    assert.match(text, /"code":"permission_denied"/, text);
    assert.match(text, /restricted to the Muse Code client/);
  });
}

test("handleChat excludes the failed selected connection and uses an allowed configured sibling", async () => {
  await seedMuse("selected", "muse-selected", 1);
  await seedMuse("sibling", "muse-sibling", 2);
  const requests: string[] = [];
  globalThis.fetch = async (_input, init?: RequestInit) => {
    const auth = new Headers(init?.headers).get("authorization") || "";
    requests.push(auth);
    if (auth.includes("muse-selected")) {
      return new Response(JSON.stringify({ error: { message: UPSTREAM_MESSAGE } }), {
        status: 403,
        headers: { "content-type": "application/json" },
      });
    }
    return Response.json({
      id: "resp_ok",
      object: "response",
      status: "completed",
      output: [
        {
          type: "message",
          role: "assistant",
          content: [{ type: "output_text", text: "sibling ok", annotations: [] }],
        },
      ],
      usage: { input_tokens: 1, output_tokens: 1, total_tokens: 2 },
    });
  };

  const response = await h.handleChat(
    h.buildRequest({
      body: {
        model: "muse-code/muse-spark-1.3",
        stream: false,
        messages: [{ role: "user", content: "hello" }],
      },
    })
  );
  assert.equal(response.status, 200);
  assert.match(await response.text(), /sibling ok/);
  assert.equal(requests.length, 2);
  assert.ok(requests[0].includes("muse-selected"));
  assert.ok(requests[1].includes("muse-sibling"));
});
