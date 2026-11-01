import assert from "node:assert/strict";
import test from "node:test";
import { createChatPipelineHarness } from "./_chatPipelineHarness.ts";
const harness = await createChatPipelineHarness("independent-muse-size");
const db = await import("../../src/lib/db/providers.ts");
test.after(() => harness.cleanup());

test("native nonstreaming declared-size gate runs before entitlement inspection reads body", async (t) => {
  await harness.resetStorage();
  const first = await db.createProviderConnection({
    provider: "muse-code",
    authType: "oauth",
    name: "synthetic-size",
    accessToken: "synthetic-size-key",
    expiresAt: new Date(Date.now() + 86400000).toISOString(),
    isActive: true,
    testStatus: "active",
    priority: 1,
  });
  let calls = 0;
  let pulls = 0;
  globalThis.fetch = async () => {
    calls++;
    assert.equal(calls, 1, "must not replay the request");
    return new Response(
      new ReadableStream<Uint8Array>(
        {
          pull(c) {
            pulls++;
            c.enqueue(new Uint8Array(65536).fill(120));
            if (pulls === 16) c.close();
          },
        },
        { highWaterMark: 0 }
      ),
      { status: 403, headers: { "content-type": "application/json", "content-length": "67108865" } }
    );
  };
  const response = await harness.handleChat(
    harness.buildRequest({
      url: "http://localhost/v1/responses",
      headers: { "x-omniroute-connection": String(first.id) },
      body: {
        model: "muse-code/muse-spark-1.3-contributor",
        input: "synthetic over-cap denied request",
        prompt_cache_key: "synthetic-size-session",
        stream: false,
      },
    })
  );
  const body = await response.text();
  t.diagnostic(JSON.stringify({ status: response.status, calls, pulls, body }));
  assert.equal(calls, 1);
  assert.match(body, /cap|exceeded/);
  assert.equal(
    pulls,
    0,
    "native declared-size rejection must happen before buffering the error body"
  );
});
