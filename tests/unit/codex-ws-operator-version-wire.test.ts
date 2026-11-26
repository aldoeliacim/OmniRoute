import assert from "node:assert/strict";
import test from "node:test";
import {
  CodexExecutor,
  __setCodexWebSocketTransportForTesting,
} from "../../open-sse/executors/codex.ts";
import {
  clearCodexClientVersionCache,
  refreshCodexClientVersion,
  resetCodexClientVersionCacheForTests,
} from "../../open-sse/config/codexClient.ts";

test("executor WS applies an operator version after late headers and aligns generated UA", async () => {
  clearCodexClientVersionCache();
  resetCodexClientVersionCacheForTests();
  const oldWs = process.env.OMNIROUTE_CODEX_WS_ENABLED;
  process.env.OMNIROUTE_CODEX_WS_ENABLED = "true";
  const connected = Promise.withResolvers<void>();
  let headers: Headers | undefined;
  let connects = 0;
  try {
    await refreshCodexClientVersion(async () =>
      Response.json({ name: "@openai/codex", version: "0.172.0" })
    );
    __setCodexWebSocketTransportForTesting(async (_url, opts) => {
      connects++;
      headers = new Headers(opts?.headers as HeadersInit);
      connected.resolve();
      return { onmessage: null, onerror: null, onclose: null, send() {}, close() {} };
    });
    const result = await new CodexExecutor().execute({
      model: "gpt-5.5",
      body: { model: "gpt-5.5", input: [], prompt_cache_key: "session-1" },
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
      upstreamExtraHeaders: { vErSiOn: "0.159.2", "X-Example": "value" },
    });
    await connected.promise;
    assert.equal(connects, 1);
    assert.equal(headers?.get("version"), "0.159.2");
    assert.match(headers?.get("user-agent") || "", /^codex-cli\/0\.159\.2 /);
    assert.equal(headers?.get("x-example"), "value");
    assert.equal(headers?.get("chatgpt-account-id"), "workspace");
    assert.equal(headers?.get("session_id"), "session-1");
    await result.response.body?.cancel();
  } finally {
    __setCodexWebSocketTransportForTesting(undefined);
    if (oldWs === undefined) delete process.env.OMNIROUTE_CODEX_WS_ENABLED;
    else process.env.OMNIROUTE_CODEX_WS_ENABLED = oldWs;
    clearCodexClientVersionCache();
    resetCodexClientVersionCacheForTests();
  }
});
