import assert from "node:assert/strict";
import dns from "node:dns";
import test, { mock } from "node:test";
import { CodexExecutor } from "../../open-sse/executors/codex.ts";
import {
  CODEX_VERSION_CACHE_TTL_MS,
  clearCodexClientVersionCache,
  refreshCodexClientVersion,
  resetCodexClientVersionCacheForTests,
} from "../../open-sse/config/codexClient.ts";
import { setSafeOutboundPinnedFetchTestOverride } from "../../src/shared/network/safeOutboundFetch.ts";

test("expired observation waits for shared registry refresh before inference", async () => {
  clearCodexClientVersionCache();
  resetCodexClientVersionCacheForTests();
  const originalNow = Date.now;
  let now = originalNow();
  Date.now = () => now;
  const originalFetch = globalThis.fetch;
  const oldWs = process.env.OMNIROUTE_CODEX_WS_ENABLED;
  process.env.OMNIROUTE_CODEX_WS_ENABLED = "false";
  const lookup = mock.method(
    dns.promises,
    "lookup",
    async () => [{ address: "8.8.8.8", family: 4 }] as never
  );
  const entered = Promise.withResolvers<void>(),
    gate = Promise.withResolvers<void>();
  let registry = 0;
  const wire: Headers[] = [];
  try {
    await refreshCodexClientVersion(async () =>
      Response.json({ name: "@openai/codex", version: "0.150.0" })
    );
    now += CODEX_VERSION_CACHE_TTL_MS + 1;
    setSafeOutboundPinnedFetchTestOverride(
      () =>
        (async () => {
          registry++;
          entered.resolve();
          await gate.promise;
          return Response.json({ name: "@openai/codex", version: "0.172.0" });
        }) as typeof fetch
    );
    globalThis.fetch = async (_url, init) => {
      wire.push(new Headers(init?.headers));
      return Response.json(
        { error: { code: "misalignment_policy_violation", message: "synthetic" } },
        { status: 403 }
      );
    };
    const request = {
      model: "gpt-5.5",
      body: { model: "gpt-5.5", input: [] },
      stream: false,
      credentials: {
        accessToken: "synthetic",
        providerSpecificData: { codexFingerprintMode: "off" },
      },
    };
    const abort = new AbortController();
    const first = new CodexExecutor().execute({ ...request, signal: abort.signal });
    const second = new CodexExecutor().execute(request);
    await entered.promise;
    await new Promise((resolve) => setImmediate(resolve));
    const beforeRelease = wire.length;
    abort.abort();
    const firstOutcome = first.then(
      () => "sent",
      () => "aborted"
    );
    gate.resolve();
    assert.equal(await firstOutcome, "aborted");
    const result = await second;
    assert.equal(beforeRelease, 0);
    assert.equal(registry, 1);
    assert.equal(wire.length, 1);
    assert.equal(result.response.status, 403);
    assert.equal(wire[0].get("version"), "0.172.0");
    assert.match(wire[0].get("user-agent") || "", /^codex-cli\/0\.172\.0 /);
  } finally {
    gate.resolve();
    Date.now = originalNow;
    globalThis.fetch = originalFetch;
    lookup.mock.restore();
    setSafeOutboundPinnedFetchTestOverride(undefined);
    if (oldWs === undefined) delete process.env.OMNIROUTE_CODEX_WS_ENABLED;
    else process.env.OMNIROUTE_CODEX_WS_ENABLED = oldWs;
    clearCodexClientVersionCache();
    resetCodexClientVersionCacheForTests();
  }
});
