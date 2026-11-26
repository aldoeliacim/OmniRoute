import assert from "node:assert/strict";
import dns from "node:dns";
import test, { mock } from "node:test";
import { setSafeOutboundPinnedFetchTestOverride } from "../../src/shared/network/safeOutboundFetch.ts";
import {
  clearCodexClientVersionCache,
  resetCodexClientVersionCacheForTests,
} from "../../open-sse/config/codexClient.ts";
import {
  fetchCodexQuota,
  unregisterCodexConnection,
} from "../../open-sse/services/codexQuotaFetcher.ts";
import {
  MinIntervalThrottle,
  resetQuotaFetchThrottle,
  setQuotaFetchThrottleForTests,
} from "../../open-sse/services/quotaFetchThrottle.ts";

test("cold quota fetch sends the discovered version and matching user agent", async () => {
  clearCodexClientVersionCache();
  resetCodexClientVersionCacheForTests();
  const lookup = mock.method(
    dns.promises,
    "lookup",
    async () => [{ address: "8.8.8.8", family: 4 }] as never
  );
  const originalFetch = globalThis.fetch;
  let registry = 0;
  let sent = 0;
  let headers: Headers | undefined;
  setQuotaFetchThrottleForTests(new MinIntervalThrottle({ minIntervalMs: 0 }));
  setSafeOutboundPinnedFetchTestOverride(
    () =>
      (async () => {
        registry++;
        return Response.json({ name: "@openai/codex", version: "0.172.0" });
      }) as typeof fetch
  );
  globalThis.fetch = async (_url, init) => {
    sent++;
    headers = new Headers(init?.headers);
    return Response.json({
      rate_limit: { primary_window: { limit_window_seconds: 18000, used_percent: 20 } },
    });
  };
  try {
    await fetchCodexQuota("synthetic-quota", {
      accessToken: "synthetic",
      providerSpecificData: { workspaceId: "workspace" },
    });
    assert.equal(registry, 1);
    assert.equal(sent, 1);
    assert.equal(headers?.get("version"), "0.172.0");
    assert.match(headers?.get("user-agent") || "", /^codex-cli\/0\.172\.0 /);
    assert.equal(headers?.get("chatgpt-account-id"), "workspace");
  } finally {
    unregisterCodexConnection("synthetic-quota");
    globalThis.fetch = originalFetch;
    resetQuotaFetchThrottle();
    lookup.mock.restore();
    setSafeOutboundPinnedFetchTestOverride(undefined);
    clearCodexClientVersionCache();
    resetCodexClientVersionCacheForTests();
  }
});
