import assert from "node:assert/strict";
import test from "node:test";

import { MuseCodeExecutor } from "../../open-sse/executors/muse-code.ts";
import { classifyProviderError } from "../../open-sse/services/errorClassifier.ts";
import { parseUpstreamError } from "../../open-sse/utils/error.ts";
import { projectMuseSubscriptionEntitlement } from "../../open-sse/utils/museSubscriptionEntitlement.ts";
import { readNonStreamingResponseBody } from "../../open-sse/handlers/chatCore/nonStreamingResponseBody.ts";

const message =
  "This API key is billed to a Muse Code subscription. Muse Code subscriptions cover requests from the Muse Code client only. Use it in Muse Code, or use a pay-as-you-go API key for other clients.";
const code = "muse_subscription_client_only";

async function executeError(status: number, error: Record<string, unknown>) {
  const originalFetch = globalThis.fetch;
  let calls = 0;
  globalThis.fetch = async () => {
    calls += 1;
    assert.equal(calls, 1, "a denial must never cause another upstream dispatch");
    return new Response(JSON.stringify({ error }), {
      status,
      headers: { "content-type": "application/json", "retry-after": "60" },
    });
  };
  try {
    const result = await new MuseCodeExecutor().execute({
      model: "muse-spark-1.3-contributor",
      body: { input: "synthetic offline probe" },
      stream: false,
      skipUpstreamRetry: status === 429,
      credentials: { apiKey: "synthetic-inference-key" },
    });
    assert.equal(calls, 1);
    // Projection belongs after native body admission, not in the wire executor.
    const payload = await readNonStreamingResponseBody(result.response, "application/json", false);
    const entitlement = projectMuseSubscriptionEntitlement("muse-code", status, payload);
    return new Response(entitlement ?? payload, {
      status,
      headers:
        entitlement === null ? result.response.headers : { "Content-Type": "application/json" },
    });
  } finally {
    globalThis.fetch = originalFetch;
  }
}

for (const upstreamCode of ["", "client_attestation_denied"]) {
  test(`Muse subscription refusal has a safe stable classification (${upstreamCode || "empty code"})`, async () => {
    const response = await executeError(403, {
      code: upstreamCode,
      type: "permission_error",
      message: `${message}\n at /srv/private/example.ts:1:2 token=synthetic-secret`,
      access_token: "synthetic-secret",
    });
    assert.equal(response.status, 403);
    assert.equal(response.headers.get("retry-after"), null);
    const body = await response.clone().json();
    assert.equal(body.error.code, code);
    assert.equal(body.error.type, "permission_error");
    assert.match(body.error.message, /Muse Code client only/);
    assert.doesNotMatch(JSON.stringify(body), /synthetic-secret|\/srv\/private|pay-as-you-go/);
    const parsed = await parseUpstreamError(response, "muse-code");
    assert.equal(parsed.errorCode, code);
    assert.equal(parsed.retryAfterMs, null);
    assert.equal(classifyProviderError(403, parsed.message, "muse-code"), null);
  });
}

test("code-only Muse attestation denial is an entitlement error, not a safety refusal", async () => {
  const response = await executeError(403, {
    code: "client_attestation_denied",
    type: "permission_error",
    message: "Client attestation denied",
  });
  assert.equal((await response.json()).error.code, code);
});

test("unrelated Muse 403s, safety codes and non-403 responses retain their meaning", async () => {
  for (const [status, error] of [
    [403, { code: "cyber_policy", type: "invalid_request_error", message }],
    [403, { code: "content_policy_violation", type: "invalid_request_error", message }],
    [403, { code: "misalignment_policy_violation", type: "invalid_request_error", message }],
    [403, { code: "account_deactivated", type: "permission_error", message }],
    [403, { code: "", type: "permission_error", message: "Permission denied" }],
    [401, { code: "invalid_api_key", type: "authentication_error", message }],
    [429, { code: "rate_limit_exceeded", type: "rate_limit_error", message }],
  ] as const) {
    const response = await executeError(status, error);
    assert.equal(response.status, status);
    assert.deepEqual(await response.json(), { error });
    assert.equal(response.headers.get("retry-after"), "60");
  }
  assert.notEqual(classifyProviderError(403, message, "claude"), null);
  assert.equal(classifyProviderError(403, "Permission denied", "muse-code"), null);
});
