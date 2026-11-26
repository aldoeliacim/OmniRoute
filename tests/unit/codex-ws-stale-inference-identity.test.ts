import assert from "node:assert/strict";
import dns from "node:dns";
import test, { mock } from "node:test";
import {
  CodexExecutor,
  __setCodexWebSocketTransportForTesting,
} from "../../open-sse/executors/codex.ts";
import {
  CODEX_VERSION_CACHE_TTL_MS,
  clearCodexClientVersionCache,
  refreshCodexClientVersion,
  resetCodexClientVersionCacheForTests,
} from "../../open-sse/config/codexClient.ts";
import { setSafeOutboundPinnedFetchTestOverride } from "../../src/shared/network/safeOutboundFetch.ts";

test("expired Codex WS waits for registry and sends the resulting identity", async () => {
  clearCodexClientVersionCache();
  resetCodexClientVersionCacheForTests();
  const originalNow = Date.now;
  let now = originalNow();
  Date.now = () => now;
  const oldWs = process.env.OMNIROUTE_CODEX_WS_ENABLED;
  process.env.OMNIROUTE_CODEX_WS_ENABLED = "true";
  const lookup = mock.method(
    dns.promises,
    "lookup",
    async () => [{ address: "8.8.8.8", family: 4 }] as never
  );
  const entered = Promise.withResolvers<void>(),
    release = Promise.withResolvers<void>();
  const connected = Promise.withResolvers<void>();
  let registry = 0,
    sends = 0;
  let headers: Headers | undefined;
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
          await release.promise;
          return Response.json({ name: "@openai/codex", version: "0.172.0" });
        }) as typeof fetch
    );
    __setCodexWebSocketTransportForTesting(async (_url, opts) => {
      headers = new Headers(opts?.headers as HeadersInit);
      connected.resolve();
      return {
        onmessage: null,
        onerror: null,
        onclose: null,
        send() {
          sends++;
        },
        close() {},
      };
    });
    const pending = new CodexExecutor().execute({
      model: "gpt-5.5",
      body: { model: "gpt-5.5", input: [] },
      stream: true,
      clientHeaders: {
        version: "0.100.0",
        "user-agent": "codex_cli_rs/0.100.0",
        "session-id": "session-1",
      },
      credentials: {
        accessToken: "synthetic",
        providerSpecificData: {
          codexFingerprintMode: "off",
          codexTransport: "websocket",
          workspaceId: "workspace",
        },
      },
      upstreamExtraHeaders: { "X-Example": "value" },
    });
    await entered.promise;
    await new Promise((resolve) => setImmediate(resolve));
    const connectedBeforeRelease = headers !== undefined;
    release.resolve();
    const result = await pending;
    await connected.promise;
    assert.equal(connectedBeforeRelease, false);
    assert.equal(registry, 1);
    assert.equal(headers?.get("version"), "0.172.0");
    assert.match(headers?.get("user-agent") || "", /^codex-cli\/0\.172\.0 /);
    assert.equal(headers?.get("x-example"), "value");
    assert.equal(headers?.get("chatgpt-account-id"), "workspace");
    assert.equal(headers?.get("session_id"), "session-1");
    await result.response.body?.cancel();
    assert.ok(sends <= 1);
  } finally {
    release.resolve();
    Date.now = originalNow;
    lookup.mock.restore();
    setSafeOutboundPinnedFetchTestOverride(undefined);
    __setCodexWebSocketTransportForTesting(undefined);
    if (oldWs === undefined) delete process.env.OMNIROUTE_CODEX_WS_ENABLED;
    else process.env.OMNIROUTE_CODEX_WS_ENABLED = oldWs;
    clearCodexClientVersionCache();
    resetCodexClientVersionCacheForTests();
  }
});
