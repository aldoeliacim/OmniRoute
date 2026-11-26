import assert from "node:assert/strict";
import test from "node:test";
import {
  clearCodexClientVersionCache,
  getCodexClientVersion,
  refreshCodexClientVersion,
  resetCodexClientVersionCacheForTests,
} from "../../open-sse/config/codexClient.ts";

test("a fresh npm observation does not start a redundant GitHub refresh", async () => {
  clearCodexClientVersionCache();
  resetCodexClientVersionCacheForTests();
  const originalContext = process.env.NODE_TEST_CONTEXT;
  const originalFetch = globalThis.fetch;
  let githubCalls = 0;
  try {
    await refreshCodexClientVersion(async () =>
      Response.json({ name: "@openai/codex", version: "0.172.0" })
    );
    await new Promise((resolve) => setImmediate(resolve));
    delete process.env.NODE_TEST_CONTEXT;
    globalThis.fetch = async () => {
      githubCalls++;
      return Response.json({});
    };
    assert.equal(getCodexClientVersion(), "0.172.0");
    await new Promise((resolve) => setImmediate(resolve));
    assert.equal(githubCalls, 0);
  } finally {
    globalThis.fetch = originalFetch;
    if (originalContext === undefined) delete process.env.NODE_TEST_CONTEXT;
    else process.env.NODE_TEST_CONTEXT = originalContext;
    clearCodexClientVersionCache();
    resetCodexClientVersionCacheForTests();
  }
});
