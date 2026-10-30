import assert from "node:assert/strict";
import test from "node:test";

import { createChatPipelineHarness } from "../integration/_chatPipelineHarness.ts";

const h = await createChatPipelineHarness("muse-entitlement-direct");
const providersDb = await import("../../src/lib/db/providers.ts");

const UPSTREAM_MESSAGE =
  "This API key is billed to a Muse Code subscription. Muse Code subscriptions cover requests from the Muse Code client only. Use it in Muse Code, or use a pay-as-you-go API key for other clients.";
const originalFetch = globalThis.fetch;

async function seedMuse(name: string, credential: string, priority: number) {
  const connection = await providersDb.createProviderConnection({
    provider: "muse-code",
    authType: "apikey",
    name,
    apiKey: credential,
    isActive: true,
    testStatus: "active",
    priority,
    providerSpecificData: { baseUrl: "https://muse.test/v1" },
  });
  assert.ok(connection?.id);
  return String(connection.id);
}

function entitlementResponse() {
  return new Response(JSON.stringify({ error: { message: UPSTREAM_MESSAGE } }), {
    status: 403,
    headers: { "content-type": "application/json" },
  });
}

function completedStreamResponse(text: string) {
  return new Response(
    [
      "event: response.output_text.delta",
      `data: ${JSON.stringify({ type: "response.output_text.delta", delta: text })}`,
      "",
      "event: response.completed",
      `data: ${JSON.stringify({
        type: "response.completed",
        response: {
          id: "resp_ok",
          object: "response",
          status: "completed",
          output: [
            {
              type: "message",
              role: "assistant",
              content: [{ type: "output_text", text, annotations: [] }],
            },
          ],
          usage: { input_tokens: 1, output_tokens: 1, total_tokens: 2 },
        },
      })}`,
      "",
      "data: [DONE]",
      "",
    ].join("\n"),
    { headers: { "content-type": "text/event-stream" } }
  );
}

function request(stream: boolean, headers: Record<string, string> = {}) {
  return h.buildRequest({
    headers,
    body: {
      model: "muse-code/muse-spark-1.3",
      stream,
      messages: [{ role: "user", content: "hello" }],
    },
  });
}

function persistedConnection(id: string) {
  const db = h.core.getDbInstance();
  return db.prepare("SELECT * FROM provider_connections WHERE id = ?").get(id);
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
      return entitlementResponse();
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

  const response = await h.handleChat(request(false));

  assert.equal(response.status, 200);
  assert.match(await response.text(), /sibling ok/);
  assert.equal(requests.length, 2);
  assert.ok(requests[0].includes("muse-selected"));
  assert.ok(requests[1].includes("muse-sibling"));
});

test("forced Muse connection returns its entitlement refusal without rotating or mutating persistent health", async () => {
  const selectedId = await seedMuse("selected", "muse-selected", 1);
  await seedMuse("sibling", "muse-sibling", 2);
  const selectedBefore = persistedConnection(selectedId);
  const requests: string[] = [];
  globalThis.fetch = async (_input, init?: RequestInit) => {
    const auth = new Headers(init?.headers).get("authorization") || "";
    requests.push(auth);
    return entitlementResponse();
  };

  const response = await h.handleChat(request(false, { "x-omniroute-connection": selectedId }));
  const body = await response.json();
  const selectedAfter = persistedConnection(selectedId);

  assert.equal(response.status, 403);
  assert.deepEqual(body, { error: { message: UPSTREAM_MESSAGE } });
  assert.equal(requests.length, 1);
  assert.ok(requests[0].includes("muse-selected"));
  assert.equal(selectedAfter.updated_at, selectedBefore.updated_at);
  assert.equal(selectedAfter.last_used_at, selectedBefore.last_used_at);
  assert.equal(selectedAfter.rate_limited_until, selectedBefore.rate_limited_until);
  assert.equal(selectedAfter.backoff_level, selectedBefore.backoff_level);
  assert.equal(selectedAfter.test_status, selectedBefore.test_status);
  assert.equal(selectedAfter.is_active, selectedBefore.is_active);
  assert.equal(selectedAfter.last_refresh_at, selectedBefore.last_refresh_at);
});

for (const stream of [false, true]) {
  test(`exhausted Muse siblings preserve the final typed refusal and persistent account state for ${stream ? "stream" : "nonstream"}`, async () => {
    const selectedId = await seedMuse("selected", "muse-selected", 1);
    const siblingId = await seedMuse("sibling", "muse-sibling", 2);
    const before = new Map([
      [selectedId, persistedConnection(selectedId)],
      [siblingId, persistedConnection(siblingId)],
    ]);
    const requests: string[] = [];
    globalThis.fetch = async (_input, init?: RequestInit) => {
      requests.push(new Headers(init?.headers).get("authorization") || "");
      return entitlementResponse();
    };

    const response = await h.handleChat(request(stream));
    const text = await response.text();

    assert.equal(response.status, 403);
    assert.deepEqual(JSON.parse(text), {
      error: {
        message:
          "[403]: This Muse Code subscription key is restricted to the Muse Code client. Use it in Muse Code, or configure a pay-as-you-go Meta Model API key for OmniRoute.",
        type: "permission_error",
        code: "permission_denied",
      },
    });
    assert.deepEqual(
      requests.map((auth) => auth.replace("Bearer ", "")),
      ["muse-selected", "muse-sibling"]
    );
    for (const id of [selectedId, siblingId]) {
      const previous = before.get(id);
      const current = persistedConnection(id);
      assert.equal(current.updated_at, previous.updated_at, `${id} updated_at`);
      assert.equal(current.last_used_at, previous.last_used_at, `${id} last_used_at`);
      assert.equal(
        current.rate_limited_until,
        previous.rate_limited_until,
        `${id} rate_limited_until`
      );
      assert.equal(current.backoff_level, previous.backoff_level, `${id} backoff_level`);
      assert.equal(current.test_status, previous.test_status, `${id} test_status`);
      assert.equal(current.is_active, previous.is_active, `${id} is_active`);
      assert.equal(current.last_refresh_at, previous.last_refresh_at, `${id} last_refresh_at`);
    }
  });
}

test("streaming handleChat completes from an allowed sibling after Muse entitlement refusal", async () => {
  await seedMuse("selected", "muse-selected", 1);
  await seedMuse("sibling", "muse-sibling", 2);
  const requests: string[] = [];
  globalThis.fetch = async (_input, init?: RequestInit) => {
    const auth = new Headers(init?.headers).get("authorization") || "";
    requests.push(auth);
    return auth.includes("muse-selected")
      ? entitlementResponse()
      : completedStreamResponse("stream sibling ok");
  };

  const response = await h.handleChat(request(true));
  const body = await response.text();

  assert.equal(response.status, 200);
  assert.match(body, /stream sibling ok/);
  assert.deepEqual(
    requests.map((auth) => auth.replace("Bearer ", "")),
    ["muse-selected", "muse-sibling"]
  );
});
