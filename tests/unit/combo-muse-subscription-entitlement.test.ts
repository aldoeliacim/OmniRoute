import test from "node:test";
import assert from "node:assert/strict";

const { handleComboChat } = await import("../../open-sse/services/combo.ts");
const { classifyMuseCodeSubscriptionEntitlement } = await import("../../open-sse/utils/error.ts");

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

test("parse -> provider -> combo returns one sanitized request-scoped error without retry or fallback", async () => {
  const attempts: string[] = [];
  const response = await handleComboChat({
    body: { messages: [{ role: "user", content: "hello" }] },
    combo: {
      name: "muse-entitlement",
      strategy: "priority",
      models: ["muse-code/llama-primary", "openai/fallback"],
      config: { maxRetries: 2, maxSetRetries: 1, retryDelayMs: 0, setRetryDelayMs: 0 },
    },
    handleSingleModel: async (_body, modelStr) => {
      attempts.push(modelStr);
      return modelStr.startsWith("muse-code/")
        ? upstream403()
        : new Response(JSON.stringify({ choices: [{ message: { content: "paid fallback" } }] }), {
            status: 200,
            headers: { "content-type": "application/json" },
          });
    },
    isModelAvailable: async () => true,
    log: log(),
    settings: { resilienceSettings: { comboCooldownWait: { enabled: false } } },
    allCombos: null,
  });

  assert.equal(response.status, 403);
  assert.deepEqual(attempts, ["muse-code/llama-primary"]);
  assert.deepEqual(await response.json(), {
    error: {
      message:
        "This Muse Code subscription key is restricted to the Muse Code client. Use it in Muse Code, or configure a pay-as-you-go Meta Model API key for OmniRoute.",
      type: "permission_error",
      code: "muse_subscription_client_only",
    },
  });
});
