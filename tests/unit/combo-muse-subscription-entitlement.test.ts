import test from "node:test";
import assert from "node:assert/strict";

const { handleComboChat } = await import("../../open-sse/services/combo.ts");
const { classifyMuseCodeSubscriptionEntitlement, parseUpstreamError } = await import(
  "../../open-sse/utils/error.ts"
);
const { readBoundedErrorBody } = await import("../../open-sse/utils/boundedErrorBody.ts");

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

test("generic upstream parser classifies Muse entitlement and consumes its input", async () => {
  const response = upstream403();
  const parsed = await parseUpstreamError(response, "muse-code");
  assert.equal(parsed.errorCode, "muse_subscription_client_only");
  assert.equal(parsed.errorType, "permission_error");
  assert.equal(response.bodyUsed, true);
});

test("non-Muse parser preserves large explicit safety errors and retry hints", async () => {
  const padding = "x".repeat(64 * 1024);
  const safety = await parseUpstreamError(
    new Response(
      JSON.stringify({
        error: {
          message: `${padding} explicit refusal`,
          type: "invalid_request_error",
          code: "content_policy_violation",
        },
      }),
      { status: 400, headers: { "content-type": "application/json" } }
    ),
    "openai"
  );
  assert.equal(safety.errorCode, "content_policy_violation");
  assert.equal(safety.errorType, "invalid_request_error");

  const retry = await parseUpstreamError(
    new Response(
      JSON.stringify({ error: { message: `${padding} quota` } }),
      { status: 429, headers: { "content-type": "application/json", "retry-after": "61" } }
    ),
    "openai"
  );
  assert.equal(retry.retryAfterMs, 61_000);
  assert.match(retry.message, /quota$/);
});

test("error body custody consumes the body and fails closed on bounds", async () => {
  const exact = upstream403();
  assert.equal((await readBoundedErrorBody(exact)).kind, "text");
  assert.equal(exact.bodyUsed, true);

  const oversized = new Response("x".repeat(64 * 1024 + 1), { status: 403 });
  assert.equal((await readBoundedErrorBody(oversized)).kind, "overflow");
  assert.equal(oversized.bodyUsed, true);

  const stalled = new Response(
    new ReadableStream<Uint8Array>({
      start(controller) {
        controller.enqueue(new TextEncoder().encode('{"error":{"message":"'));
      },
    }),
    { status: 403 }
  );
  assert.equal((await readBoundedErrorBody(stalled, { timeoutMs: 100 })).kind, "timeout");
  assert.equal(stalled.bodyUsed, true);

  const controller = new AbortController();
  controller.abort();
  assert.equal((await readBoundedErrorBody(upstream403(), { signal: controller.signal })).kind, "aborted");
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
