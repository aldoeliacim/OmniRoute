import assert from "node:assert/strict";
import dns from "node:dns";
import test, { mock } from "node:test";
import { setSafeOutboundPinnedFetchTestOverride } from "../../src/shared/network/safeOutboundFetch.ts";
import {
  clearCodexClientVersionCache,
  resetCodexClientVersionCacheForTests,
} from "../../open-sse/config/codexClient.ts";
import { getCodexUsage, setCodexUsageFetchForTests } from "../../open-sse/services/usage/codex.ts";
import {
  resetQuotaFetchThrottle,
  setQuotaFetchThrottleForTests,
  MinIntervalThrottle,
} from "../../open-sse/services/quotaFetchThrottle.ts";

test("cold Codex usage sends the registry identity on its real transport boundary", async () => {
  clearCodexClientVersionCache();
  resetCodexClientVersionCacheForTests();
  const lookup = mock.method(
    dns.promises,
    "lookup",
    async () => [{ address: "8.8.8.8", family: 4 }] as never
  );
  let registries = 0;
  let sends = 0;
  let observed: Headers | undefined;
  setSafeOutboundPinnedFetchTestOverride(
    () =>
      (async () => {
        registries++;
        return Response.json({ name: "@openai/codex", version: "0.172.0" });
      }) as typeof fetch
  );
  setQuotaFetchThrottleForTests(new MinIntervalThrottle({ minIntervalMs: 0 }));
  setCodexUsageFetchForTests(async (_url, init) => {
    sends++;
    observed = new Headers(init?.headers);
    return Response.json({ plan_type: "plus", rate_limit: {} });
  });
  try {
    await getCodexUsage("synthetic", { workspaceId: "workspace" });
    assert.equal(registries, 1);
    assert.equal(sends, 1);
    assert.equal(observed?.get("version"), "0.172.0");
    assert.match(observed?.get("user-agent") || "", /^codex-cli\/0\.172\.0 /);
    assert.equal(observed?.get("chatgpt-account-id"), "workspace");
  } finally {
    setCodexUsageFetchForTests(null);
    resetQuotaFetchThrottle();
    setSafeOutboundPinnedFetchTestOverride(undefined);
    lookup.mock.restore();
    clearCodexClientVersionCache();
    resetCodexClientVersionCacheForTests();
  }
});
