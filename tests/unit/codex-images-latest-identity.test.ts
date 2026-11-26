import assert from "node:assert/strict";
import dns from "node:dns";
import test, { mock } from "node:test";
import { setSafeOutboundPinnedFetchTestOverride } from "../../src/shared/network/safeOutboundFetch.ts";
import {
  clearCodexClientVersionCache,
  resetCodexClientVersionCacheForTests,
} from "../../open-sse/config/codexClient.ts";
import { handleImageGeneration } from "../../open-sse/handlers/imageGeneration.ts";

test("both Codex image routes send a fresh coherent identity", async () => {
  const lookup = mock.method(
    dns.promises,
    "lookup",
    async () => [{ address: "8.8.8.8", family: 4 }] as never
  );
  const originalFetch = globalThis.fetch;
  let registries = 0;
  const seen: Array<{ url: string; headers: Headers }> = [];
  setSafeOutboundPinnedFetchTestOverride(
    () =>
      (async () => {
        registries++;
        return Response.json({ name: "@openai/codex", version: "0.172.0" });
      }) as typeof fetch
  );
  globalThis.fetch = async (url, init) => {
    seen.push({ url: String(url), headers: new Headers(init?.headers) });
    return Response.json({ error: { message: "synthetic refusal" } }, { status: 403 });
  };
  try {
    for (const model of ["codex/gpt-image-2", "codex/gpt-5.6"]) {
      clearCodexClientVersionCache();
      resetCodexClientVersionCacheForTests();
      await handleImageGeneration({
        body: { model, prompt: "synthetic" },
        credentials: { accessToken: "synthetic" },
        log: null,
      });
    }
    assert.equal(registries, 2);
    assert.equal(seen.length, 2);
    assert.match(seen[0].url, /\/images\/generations$/);
    assert.match(seen[1].url, /\/responses$/);
    for (const request of seen) {
      assert.equal(request.headers.get("version"), "0.172.0");
      assert.match(request.headers.get("user-agent") || "", /^codex-cli\/0\.172\.0 /);
    }
  } finally {
    globalThis.fetch = originalFetch;
    setSafeOutboundPinnedFetchTestOverride(undefined);
    lookup.mock.restore();
    clearCodexClientVersionCache();
    resetCodexClientVersionCacheForTests();
  }
});
