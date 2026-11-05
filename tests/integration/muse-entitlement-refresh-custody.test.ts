import assert from "node:assert/strict";
import test from "node:test";
import { MuseCodeExecutor } from "../../open-sse/executors/muse-code.ts";
import { createChatPipelineHarness } from "./_chatPipelineHarness.ts";

const harness = await createChatPipelineHarness("muse-refresh-custody");
const db = await import("../../src/lib/db/providers.ts");
const originalRefresh = MuseCodeExecutor.prototype.refreshCredentials;
let refreshes = 0;
test.beforeEach(async () => {
  await harness.resetStorage();
  refreshes = 0;
  MuseCodeExecutor.prototype.refreshCredentials = async () => {
    refreshes++;
    return { accessToken: "synthetic-refreshed-key" };
  };
});
test.afterEach(() => {
  MuseCodeExecutor.prototype.refreshCredentials = originalRefresh;
});
test.after(() => harness.cleanup());

for (const stream of [false, true]) {
  test(`native entitlement skips successful credential recovery in every owner, stream=${stream}`, async () => {
    const connection = await db.createProviderConnection({
      provider: "muse-code",
      authType: "oauth",
      name: "synthetic-refresh",
      accessToken: "synthetic-original-key",
      expiresAt: new Date(Date.now() + 86400000).toISOString(),
      isActive: true,
      testStatus: "active",
    });
    let calls = 0;
    globalThis.fetch = async () => {
      calls++;
      return new Response(
        JSON.stringify({
          error: {
            code: "client_attestation_denied",
            type: "permission_error",
            message: "Client attestation denied",
          },
        }),
        { status: 403, headers: { "content-type": "application/json" } }
      );
    };
    const response = await harness.handleChat(
      harness.buildRequest({
        url: "http://localhost/v1/responses",
        headers: { "x-omniroute-connection": String(connection.id) },
        body: {
          model: "muse-code/muse-spark-1.3-contributor",
          input: "fresh synthetic entitlement recovery request",
          prompt_cache_key: "synthetic-refresh-session",
          stream,
        },
      })
    );
    assert.equal(response.status, 403);
    assert.match(await response.text(), /muse_subscription_client_only/);
    assert.equal(refreshes, 0, "a successful remint must never be requested for entitlement");
    assert.equal(calls, 1, "no replay through pipeline or secondary streaming refresh");
    const after = await db.getProviderConnectionById(String(connection.id));
    assert.equal(
      after.accessToken,
      "synthetic-original-key",
      "no refreshed credential may be persisted"
    );
  });
}

for (const status of [401, 403]) {
  for (const stream of [false, true]) {
    test(`ordinary ${status} still refreshes successfully, stream=${stream}`, async () => {
      const connection = await db.createProviderConnection({
        provider: "muse-code",
        authType: "oauth",
        name: "synthetic-ordinary-auth",
        accessToken: "synthetic-original-key",
        expiresAt: new Date(Date.now() + 86400000).toISOString(),
        isActive: true,
        testStatus: "active",
      });
      let calls = 0;
      globalThis.fetch = async (_input, init) => {
        calls++;
        if (calls === 1)
          return new Response(
            JSON.stringify({
              error: {
                code: "invalid_api_key",
                type: "authentication_error",
                message: "Invalid API key",
              },
            }),
            { status, headers: { "content-type": "application/json" } }
          );
        assert.equal(calls, 2);
        assert.equal(
          new Headers(init?.headers).get("authorization"),
          "Bearer synthetic-refreshed-key"
        );
        if (stream) {
          return new Response(
            'event: response.output_text.delta\ndata: {"type":"response.output_text.delta","delta":"synthetic auth recovered"}\n\n' +
              'event: response.completed\ndata: {"type":"response.completed","response":{"id":"resp_auth_control","object":"response","status":"completed","output":[]}}\n\n',
            { headers: { "content-type": "text/event-stream" } }
          );
        }
        return new Response(
          JSON.stringify({
            id: "resp_auth_control",
            object: "response",
            status: "completed",
            output: [
              {
                type: "message",
                role: "assistant",
                content: [{ type: "output_text", text: "synthetic auth recovered" }],
              },
            ],
          }),
          { headers: { "content-type": "application/json" } }
        );
      };
      const response = await harness.handleChat(
        harness.buildRequest({
          url: "http://localhost/v1/responses",
          headers: { "x-omniroute-connection": String(connection.id) },
          body: {
            model: "muse-code/muse-spark-1.3-contributor",
            input: "fresh ordinary authentication recovery control",
            prompt_cache_key: `synthetic-ordinary-auth-${connection.id}`,
            stream,
          },
        })
      );
      assert.equal(response.status, 200, await response.clone().text());
      assert.match(await response.text(), /synthetic auth recovered/);
      assert.equal(refreshes, 1);
      assert.equal(calls, 2);
      assert.equal(
        (await db.getProviderConnectionById(String(connection.id))).accessToken,
        "synthetic-refreshed-key"
      );
    });
  }
}
