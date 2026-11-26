import assert from "node:assert/strict";
import dns from "node:dns";
import test, { mock } from "node:test";
import { setSafeOutboundPinnedFetchTestOverride } from "../../src/shared/network/safeOutboundFetch.ts";
import {
  clearCodexClientVersionCache,
  resetCodexClientVersionCacheForTests,
} from "../../open-sse/config/codexClient.ts";
import { getCodexUsage, setCodexUsageFetchForTests } from "../../open-sse/services/usage/codex.ts";
import { fetchCodexWorkspaceInfo } from "../../open-sse/services/usage/codexWorkspace.ts";
import {
  MinIntervalThrottle,
  resetQuotaFetchThrottle,
  setQuotaFetchThrottleForTests,
} from "../../open-sse/services/quotaFetchThrottle.ts";

test("cold workspace and usage share one in-flight registry lookup", async () => {
  clearCodexClientVersionCache();
  resetCodexClientVersionCacheForTests();
  const lookup = mock.method(
    dns.promises,
    "lookup",
    async () => [{ address: "8.8.8.8", family: 4 }] as never
  );
  const entered = Promise.withResolvers<void>();
  const release = Promise.withResolvers<void>();
  let count = 0;
  const versions: string[] = [];
  setQuotaFetchThrottleForTests(new MinIntervalThrottle({ minIntervalMs: 0 }));
  setSafeOutboundPinnedFetchTestOverride(
    () =>
      (async () => {
        count++;
        entered.resolve();
        await release.promise;
        return Response.json({ name: "@openai/codex", version: "0.172.0" });
      }) as typeof fetch
  );
  setCodexUsageFetchForTests(async (_url, init) => {
    versions.push(new Headers(init.headers).get("version") || "");
    return Response.json({ rate_limit: {} });
  });
  try {
    const usage = getCodexUsage("synthetic");
    const workspace = fetchCodexWorkspaceInfo("synthetic", null, {
      fetchImpl: async (_url, init) => {
        versions.push(new Headers(init?.headers).get("version") || "");
        return Response.json({ accounts: {} });
      },
    });
    await entered.promise;
    assert.deepEqual(versions, []);
    release.resolve();
    await Promise.all([usage, workspace]);
    assert.equal(count, 1);
    assert.deepEqual(versions.sort(), ["0.172.0", "0.172.0"]);
  } finally {
    release.resolve();
    setCodexUsageFetchForTests(null);
    resetQuotaFetchThrottle();
    setSafeOutboundPinnedFetchTestOverride(undefined);
    lookup.mock.restore();
    clearCodexClientVersionCache();
    resetCodexClientVersionCacheForTests();
  }
});
