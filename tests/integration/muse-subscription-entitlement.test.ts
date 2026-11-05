import assert from "node:assert/strict";
import test from "node:test";

import { createChatPipelineHarness } from "./_chatPipelineHarness.ts";

const harness = await createChatPipelineHarness("muse-entitlement");
// Import after the harness establishes its private DATA_DIR.
const providersDb = await import("../../src/lib/db/providers.ts");
const { getCircuitBreaker } = await import("../../src/shared/utils/circuitBreaker.ts");
const { isModelLocked } = await import("../../open-sse/services/accountFallback.ts");
const model = "muse-spark-1.3-contributor";
const message =
  "This API key is billed to a Muse Code subscription. Muse Code subscriptions cover requests from the Muse Code client only.";

test.beforeEach(() => harness.resetStorage());
test.afterEach(() => harness.resetStorage());
test.after(() => harness.cleanup());

for (const mode of ["unpinned", "session", "forced"] as const) {
  for (const stream of [false, true]) {
    test(`native direct Muse ${mode}, stream=${stream}: deny once without poisoning account selection`, async () => {
      const first = await providersDb.createProviderConnection({
        provider: "muse-code",
        authType: "oauth",
        name: "synthetic-first",
        accessToken: "synthetic-muse-key-a",
        expiresAt: new Date(Date.now() + 86_400_000).toISOString(),
        isActive: true,
        testStatus: "active",
        priority: 1,
      });
      if (mode !== "unpinned") {
        await providersDb.createProviderConnection({
          provider: "muse-code",
          authType: "oauth",
          name: "synthetic-sibling",
          accessToken: "synthetic-muse-key-b",
          expiresAt: new Date(Date.now() + 86_400_000).toISOString(),
          isActive: true,
          testStatus: "active",
          priority: 2,
        });
      }
      let calls = 0;
      let allowSuccess = false;
      let selectedAuthorization: string | null = null;
      globalThis.fetch = async (input, init) => {
        calls += 1;
        assert.equal(new URL(String(input)).pathname, "/v1/responses");
        const wire = String(init?.body);
        assert.match(
          wire,
          allowSuccess ? /independent ordinary request/ : /synthetic denied request/
        );
        if (allowSuccess) assert.doesNotMatch(wire, /synthetic denied request/);
        const authorization = new Headers(init?.headers).get("authorization");
        assert.ok(
          ["Bearer synthetic-muse-key-a", "Bearer synthetic-muse-key-b"].includes(
            authorization ?? ""
          )
        );
        selectedAuthorization ??= authorization;
        assert.equal(
          authorization,
          selectedAuthorization,
          "the positive control stays on the selected owner"
        );
        if (mode === "forced") assert.equal(authorization, "Bearer synthetic-muse-key-a");
        assert.equal(calls, allowSuccess ? 2 : 1, "no replay, remint or sibling dispatch");
        if (allowSuccess) {
          return new Response(
            JSON.stringify({
              id: "resp_synthetic",
              object: "response",
              status: "completed",
              model,
              output: [
                {
                  type: "message",
                  role: "assistant",
                  content: [{ type: "output_text", text: "offline success" }],
                },
              ],
              usage: { input_tokens: 1, output_tokens: 2, total_tokens: 3 },
            }),
            { headers: { "content-type": "application/json" } }
          );
        }
        return new Response(
          JSON.stringify({ error: { code: "", type: "permission_error", message } }),
          {
            status: 403,
            headers: { "content-type": "application/json", "retry-after": "60" },
          }
        );
      };
      const request = (successful = false) =>
        harness.buildRequest({
          url: "http://localhost/v1/responses",
          headers: mode === "forced" ? { "x-omniroute-connection": String(first.id) } : {},
          body: {
            model: `muse-code/${model}`,
            input: successful ? "independent ordinary request" : "synthetic denied request",
            stream: successful ? false : stream,
            ...(mode !== "unpinned" ? { prompt_cache_key: "synthetic-session" } : {}),
          },
        });
      const before = await providersDb.getProviderConnections({ provider: "muse-code" });
      const breakerBefore = getCircuitBreaker("muse-code").getStatus();
      const denied = await harness.handleChat(request());
      assert.equal(denied.status, 403, await denied.clone().text());
      assert.equal(calls, 1);
      assert.equal(denied.headers.get("retry-after"), null);
      const body = await denied.json();
      assert.equal(body.error.code, "muse_subscription_client_only");
      assert.equal(body.error.type, "permission_error");
      assert.doesNotMatch(
        JSON.stringify(body),
        /cooling down|expired|exhausted|synthetic-muse-key/
      );
      const health = (rows: typeof before) =>
        rows.map((row) => ({
          id: row.id,
          isActive: row.isActive,
          testStatus: row.testStatus,
          rateLimitedUntil: row.rateLimitedUntil,
          backoffLevel: row.backoffLevel,
          lastErrorType: row.lastErrorType,
          lastError: row.lastError,
          lastErrorAt: row.lastErrorAt,
          errorCode: row.errorCode,
        }));
      assert.deepEqual(
        health(await providersDb.getProviderConnections({ provider: "muse-code" })),
        health(before)
      );
      for (const row of before)
        assert.equal(isModelLocked("muse-code", String(row.id), model), false);
      const breakerAfter = getCircuitBreaker("muse-code").getStatus();
      // Native dispatch installs provider-specific thresholds; compare health, not configuration.
      for (const field of [
        "state",
        "failureCount",
        "lastFailureTime",
        "openCycleCount",
        "kindFailureCounts",
        "transitionHistory",
      ] as const) {
        assert.deepEqual(breakerAfter[field], breakerBefore[field], field);
      }
      // A separate ordinary request is allowed; the refused content is never replayed.
      allowSuccess = true;
      const success = await harness.handleChat(request(true));
      assert.equal(success.status, 200);
      assert.match(await success.text(), /offline success/);
      assert.equal(calls, 2);
      assert.equal(
        success.headers.get("x-omniroute-selected-connection-id"),
        denied.headers.get("x-omniroute-selected-connection-id")
      );
      assert.ok(
        before.some((row) => row.id === success.headers.get("x-omniroute-selected-connection-id"))
      );
    });
  }
}
