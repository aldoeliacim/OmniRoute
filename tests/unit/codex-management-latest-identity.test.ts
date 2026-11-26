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
import { executeCliProxyApiCall } from "../../src/lib/cliproxyCompat/managementApi.ts";

test("management Codex calls use a fresh discovered identity", async () => {
  clearCodexClientVersionCache();
  resetCodexClientVersionCacheForTests();
  const lookup = mock.method(
    dns.promises,
    "lookup",
    async () => [{ address: "8.8.8.8", family: 4 }] as never
  );
  const original = globalThis.fetch;
  let registry = 0,
    sends = 0;
  let headers: Headers | undefined;
  setSafeOutboundPinnedFetchTestOverride(
    () =>
      (async () => {
        registry++;
        return Response.json({ name: "@openai/codex", version: "0.172.0" });
      }) as typeof fetch
  );
  globalThis.fetch = async (_url, init) => {
    sends++;
    headers = new Headers(init?.headers);
    return Response.json({ ok: true });
  };
  try {
    const connection = await createProviderConnection({
      provider: "codex",
      authType: "oauth",
      name: "synthetic",
      accessToken: "synthetic",
      isActive: true,
      testStatus: "active",
      providerSpecificData: { workspaceId: "workspace" },
    });
    const response = await executeCliProxyApiCall({
      auth_index: String(connection.id),
      method: "GET",
      url: "https://chatgpt.com/backend-api/wham/usage",
    });
    assert.equal(response.status_code, 200);
    assert.equal(registry, 1);
    assert.equal(sends, 1);
    assert.equal(headers?.get("version"), "0.172.0");
    assert.match(headers?.get("user-agent") || "", /^codex-cli\/0\.172\.0 /);
    assert.equal(headers?.get("chatgpt-account-id"), "workspace");
  } finally {
    globalThis.fetch = original;
    lookup.mock.restore();
    setSafeOutboundPinnedFetchTestOverride(undefined);
    clearCodexClientVersionCache();
    resetCodexClientVersionCacheForTests();
    resetDbInstance();
  }
});
