import test from "node:test";
import assert from "node:assert/strict";

const { handleComboChat } = await import("../../open-sse/services/combo.ts");
const { classifyMuseCodeSubscriptionEntitlement, parseUpstreamError } = await import(
  "../../open-sse/utils/error.ts"
);

const UPSTREAM_MESSAGE =
  "This API key is billed to a Muse Code subscription. Muse Code subscriptions cover requests from the Muse Code client only. Use it in Muse Code, or use a pay-as-you-go API key for other clients.";

function upstream403(message = UPSTREAM_MESSAGE): Response {
  return new Response(JSON.stringify({ error: { message } }), {
    status: 403,
    headers: { "content-type": "application/json" },
  });
}

function log() {
  return { info() {}, warn() {}, error() {}, debug() {} };
}

test("classifies only the documented structured Muse Code 403", () => {
  assert.deepEqual(
    classifyMuseCodeSubscriptionEntitlement({
      provider: "muse-code",
      status: 403,
      errorBody: { error: { message: UPSTREAM_MESSAGE } },
    }),
    {
      status: 403,
      message:
        "This Muse Code subscription key is restricted to the Muse Code client. Use it in Muse Code, or configure a pay-as-you-go Meta Model API key for OmniRoute.",
      type: "permission_error",
      code: "muse_subscription_client_only",
    }
  );
});

test("does not classify neighboring 403 cases", () => {
  const cases = [
    { provider: "openai", status: 403, errorBody: { error: { message: UPSTREAM_MESSAGE } } },
    { provider: "muse-code", status: 401, errorBody: { error: { message: UPSTREAM_MESSAGE } } },
    {
      provider: "muse-code",
      status: 403,
      errorBody: { error: { message: `${UPSTREAM_MESSAGE} changed` } },
    },
    { provider: "muse-code", status: 403, errorBody: { error: { message: "quota exceeded" } } },
    {
      provider: "muse-code",
      status: 403,
      errorBody: { error: { message: "safety policy refusal" } },
    },
    { provider: "muse-code", status: 403, errorBody: { message: UPSTREAM_MESSAGE } },
  ];
  for (const candidate of cases) {
    assert.equal(classifyMuseCodeSubscriptionEntitlement(candidate), null);
  }
});

test("shared upstream boundary classifies exact bytes without consuming the original", async () => {
  const response = upstream403();
  const parsed = await parseUpstreamError(response, "muse-code");
  assert.equal(parsed.errorCode, "muse_subscription_client_only");
  assert.equal(parsed.errorType, "permission_error");
  assert.equal(response.bodyUsed, false);
  assert.deepEqual(await response.json(), { error: { message: UPSTREAM_MESSAGE } });
});

test("shared upstream boundary abandons oversized and stalled bodies", async () => {
  const oversized = new Response("x".repeat(256 * 1024 + 1), { status: 403 });
  const oversizedParsed = await parseUpstreamError(oversized, "muse-code");
  assert.notEqual(oversizedParsed.errorCode, "muse_subscription_client_only");
  assert.equal(oversized.bodyUsed, false);

  const stalled = new Response(
    new ReadableStream<Uint8Array>({
      start(controller) {
        controller.enqueue(new TextEncoder().encode('{"error":{"message":"'));
      },
    }),
    { status: 403 }
  );
  const started = Date.now();
  const stalledParsed = await parseUpstreamError(stalled, "muse-code");
  assert.notEqual(stalledParsed.errorCode, "muse_subscription_client_only");
  assert.ok(Date.now() - started < 1_800);
  assert.equal(stalled.bodyUsed, false);
});

test("combo preserves explicitly configured fallback after a typed Muse entitlement failure", async () => {
  const attempts: string[] = [];
  const response = await handleComboChat({
    body: { messages: [{ role: "user", content: "hello" }] },
    combo: {
      name: "muse-entitlement",
      strategy: "priority",
      models: ["muse-code/llama-primary", "openai/fallback"],
      config: { maxRetries: 0, maxSetRetries: 0, retryDelayMs: 0, setRetryDelayMs: 0 },
    },
    handleSingleModel: async (_body, modelStr) => {
      attempts.push(modelStr);
      return modelStr.startsWith("muse-code/")
        ? new Response(
            JSON.stringify({
              error: {
                message: "Muse subscription credential is unavailable to this client",
                type: "permission_error",
                code: "muse_subscription_client_only",
              },
            }),
            { status: 403, headers: { "content-type": "application/json" } }
          )
        : Response.json({ choices: [{ message: { content: "configured fallback" } }] });
    },
    isModelAvailable: async () => true,
    log: log(),
    settings: { resilienceSettings: { comboCooldownWait: { enabled: false } } },
    allCombos: null,
  });

  assert.equal(response.status, 200);
  assert.deepEqual(attempts, ["muse-code/llama-primary", "openai/fallback"]);
});
