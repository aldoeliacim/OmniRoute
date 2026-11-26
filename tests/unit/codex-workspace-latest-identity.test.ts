import assert from "node:assert/strict";
import dns from "node:dns";
import test, { mock } from "node:test";
import { setSafeOutboundPinnedFetchTestOverride } from "../../src/shared/network/safeOutboundFetch.ts";
import {
  clearCodexClientVersionCache,
  resetCodexClientVersionCacheForTests,
} from "../../open-sse/config/codexClient.ts";
import { fetchCodexWorkspaceInfo } from "../../open-sse/services/usage/codexWorkspace.ts";

test("cold workspace fetch waits for registry and sends one coherent identity", async () => {
  clearCodexClientVersionCache();
  resetCodexClientVersionCacheForTests();
  const lookup = mock.method(
    dns.promises,
    "lookup",
    async () => [{ address: "8.8.8.8", family: 4 }] as never
  );
  let registryCalls = 0;
  let workspaceCalls = 0;
  let observed: Headers | undefined;
  setSafeOutboundPinnedFetchTestOverride(
    () =>
      (async () => {
        registryCalls++;
        return Response.json({ name: "@openai/codex", version: "0.172.0" });
      }) as typeof fetch
  );
  try {
    await fetchCodexWorkspaceInfo("synthetic", "synthetic-workspace", {
      fetchImpl: async (_url, init) => {
        workspaceCalls++;
        observed = new Headers(init?.headers);
        return Response.json({ accounts: {} });
      },
    });
    assert.equal(registryCalls, 1);
    assert.equal(workspaceCalls, 1);
    assert.equal(observed?.get("version"), "0.172.0");
    assert.match(observed?.get("user-agent") || "", /^codex-cli\/0\.172\.0 /);
    assert.equal(observed?.get("chatgpt-account-id"), "synthetic-workspace");
  } finally {
    lookup.mock.restore();
    setSafeOutboundPinnedFetchTestOverride(undefined);
    clearCodexClientVersionCache();
    resetCodexClientVersionCacheForTests();
  }
});
