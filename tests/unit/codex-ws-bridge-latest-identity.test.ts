import assert from "node:assert/strict";
import dns from "node:dns";
import test, { mock } from "node:test";
import { setSafeOutboundPinnedFetchTestOverride } from "../../src/shared/network/safeOutboundFetch.ts";
import {
  clearCodexClientVersionCache,
  resetCodexClientVersionCacheForTests,
} from "../../open-sse/config/codexClient.ts";
import { createProviderConnection } from "../../src/lib/db/providers.ts";
import { resetDbInstance } from "../../src/lib/db/core.ts";
import { POST } from "../../src/app/api/internal/codex-responses-ws/route.ts";

test("the independent WS bridge prepares the registry identity before returning headers", async () => {
  process.env.OMNIROUTE_WS_BRIDGE_SECRET = "synthetic-secret";
  clearCodexClientVersionCache();
  resetCodexClientVersionCacheForTests();
  const lookup = mock.method(
    dns.promises,
    "lookup",
    async () => [{ address: "8.8.8.8", family: 4 }] as never
  );
  let calls = 0;
  setSafeOutboundPinnedFetchTestOverride(
    () =>
      (async () => {
        calls++;
        return Response.json({ name: "@openai/codex", version: "0.172.0" });
      }) as typeof fetch
  );
  try {
    await createProviderConnection({
      provider: "codex",
      authType: "oauth",
      name: "synthetic",
      accessToken: "synthetic",
      isActive: true,
      testStatus: "active",
    });
    const response = await POST(
      new Request("http://omniroute.local/api/internal/codex-responses-ws", {
        method: "POST",
        headers: {
          "content-type": "application/json",
          "x-omniroute-ws-bridge-secret": "synthetic-secret",
        },
        body: JSON.stringify({
          action: "prepare",
          requestUrl: "http://omniroute.local/v1/responses",
          headers: {},
          response: { model: "codex/gpt-5.5", input: "synthetic" },
        }),
      })
    );
    const body = await response.json();
    assert.equal(response.status, 200, JSON.stringify(body));
    assert.equal(calls, 1);
    const headers = new Headers(body.headers);
    assert.equal(headers.get("version"), "0.172.0");
    assert.match(headers.get("user-agent") || "", /^codex-cli\/0\.172\.0 /);
  } finally {
    lookup.mock.restore();
    setSafeOutboundPinnedFetchTestOverride(undefined);
    clearCodexClientVersionCache();
    resetCodexClientVersionCacheForTests();
    resetDbInstance();
    delete process.env.OMNIROUTE_WS_BRIDGE_SECRET;
  }
});
