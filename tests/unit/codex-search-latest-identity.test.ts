import assert from "node:assert/strict";
import dns from "node:dns";
import test, { mock } from "node:test";
import { setSafeOutboundPinnedFetchTestOverride } from "../../src/shared/network/safeOutboundFetch.ts";
import {
  clearCodexClientVersionCache,
  resetCodexClientVersionCacheForTests,
} from "../../open-sse/config/codexClient.ts";
import { SEARCH_PROVIDERS } from "../../open-sse/config/searchRegistry.ts";
import { executeCodexSearch } from "../../open-sse/handlers/search/codexSearch.ts";
import { resetDbInstance } from "../../src/lib/db/core.ts";
import { closeCallLogSaves } from "../../src/lib/usage/callLogs.ts";

test("Codex search sends the fresh discovered identity once on a synthetic refusal", async () => {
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
    return Response.json(
      { error: { code: "synthetic_refusal", message: "synthetic" } },
      { status: 403 }
    );
  };
  try {
    await executeCodexSearch(
      SEARCH_PROVIDERS["codex-search"],
      { query: "synthetic", maxResults: 1, token: "synthetic" },
      { globalStartTime: Date.now(), globalTimeoutMs: 10000 },
      () => {
        throw new Error("unexpected result");
      }
    );
    assert.equal(registry, 1);
    assert.equal(sends, 1);
    assert.equal(headers?.get("version"), "0.172.0");
    assert.match(headers?.get("user-agent") || "", /^codex-cli\/0\.172\.0 /);
  } finally {
    globalThis.fetch = original;
    lookup.mock.restore();
    setSafeOutboundPinnedFetchTestOverride(undefined);
    clearCodexClientVersionCache();
    resetCodexClientVersionCacheForTests();
    await closeCallLogSaves(500);
    resetDbInstance();
  }
});
