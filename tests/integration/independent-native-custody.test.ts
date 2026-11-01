import assert from "node:assert/strict";
import test from "node:test";
import { createChatPipelineHarness } from "./_chatPipelineHarness.ts";
const harness = await createChatPipelineHarness("independent-muse-custody");
const db = await import("../../src/lib/db/providers.ts");
const { getCircuitBreaker } = await import("../../src/shared/utils/circuitBreaker.ts");
const model = "muse-spark-1.3-contributor";
const phrase = "Muse Code subscriptions cover requests from the Muse Code client only.";
test.beforeEach(() => harness.resetStorage());
test.afterEach(() => harness.resetStorage());
test.after(() => harness.cleanup());
const health = (rows: Array<Record<string, unknown>>) =>
  rows.map((row) => ({
    id: row.id,
    isActive: row.isActive,
    testStatus: row.testStatus,
    rateLimitedUntil: row.rateLimitedUntil,
    backoffLevel: row.backoffLevel,
    lastErrorType: row.lastErrorType,
    errorCode: row.errorCode,
  }));

for (const mode of ["body-failure", "parent-safety-code"] as const) {
  test(`actual native direct pinned Muse: ${mode} retains upstream semantics`, async (t) => {
    const first = await db.createProviderConnection({
      provider: "muse-code",
      authType: "oauth",
      name: "synthetic-custody",
      accessToken: "synthetic-custody-key",
      expiresAt: new Date(Date.now() + 86400000).toISOString(),
      isActive: true,
      testStatus: "active",
      priority: 1,
    });
    let calls = 0;
    globalThis.fetch = async () => {
      calls++;
      assert.equal(calls, 1, "no replay of rejected request");
      if (mode === "parent-safety-code")
        return new Response(
          JSON.stringify({
            code: "content_policy_violation",
            error: { code: "", type: "permission_error", message: phrase },
          }),
          { status: 403, headers: { "content-type": "application/json" } }
        );
      return new Response(
        new ReadableStream<Uint8Array>({
          start(c) {
            setTimeout(() => c.error(new TypeError("synthetic upstream body interrupted")), 20);
          },
        }),
        { status: 403, headers: { "content-type": "application/json" } }
      );
    };
    const before = health(await db.getProviderConnections({ provider: "muse-code" }));
    const response = await harness.handleChat(
      harness.buildRequest({
        url: "http://localhost/v1/responses",
        headers: { "x-omniroute-connection": String(first.id) },
        body: {
          model: `muse-code/${model}`,
          input: "synthetic denied custody request",
          prompt_cache_key: `synthetic-custody-${mode}`,
          stream: true,
        },
      })
    );
    const text = await response.text();
    t.diagnostic(
      JSON.stringify({
        mode,
        status: response.status,
        calls,
        before,
        after: health(await db.getProviderConnections({ provider: "muse-code" })),
        breaker: getCircuitBreaker("muse-code").getStatus(),
        body: text,
      })
    );
    assert.equal(
      response.status,
      403,
      "reading an error body must not convert known 403 to retryable transport failure"
    );
    assert.equal(calls, 1);
    if (mode === "parent-safety-code") {
      assert.match(text, /content_policy_violation/);
      assert.doesNotMatch(text, /muse_subscription_client_only/);
    }
  });
}
