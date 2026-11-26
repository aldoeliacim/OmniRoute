import assert from "node:assert/strict";
import test from "node:test";
import { CodexExecutor } from "../../open-sse/executors/codex.ts";
import {
  refreshCodexClientVersion,
  clearCodexClientVersionCache,
  resetCodexClientVersionCacheForTests,
} from "../../open-sse/config/codexClient.ts";

test("HTTP operator version override keeps generated UA coherent while preserving other headers", async () => {
  clearCodexClientVersionCache();
  resetCodexClientVersionCacheForTests();
  const oldFetch = globalThis.fetch;
  const oldWs = process.env.OMNIROUTE_CODEX_WS_ENABLED;
  process.env.OMNIROUTE_CODEX_WS_ENABLED = "false";
  let captured: Headers | undefined;
  let sends = 0;
  try {
    await refreshCodexClientVersion(async () =>
      Response.json({ name: "@openai/codex", version: "0.172.0" })
    );
    globalThis.fetch = async (_url, init) => {
      sends++;
      captured = new Headers(init?.headers);
      return Response.json(
        { error: { code: "misalignment_policy_violation", message: "synthetic" } },
        { status: 403 }
      );
    };
    const result = await new CodexExecutor().execute({
      model: "gpt-5.5",
      body: { model: "gpt-5.5", input: [], prompt_cache_key: "session-1" },
      stream: false,
      clientHeaders: {
        version: "0.100.0",
        "user-agent": "codex_cli_rs/0.100.0",
        "session-id": "session-1",
      },
      credentials: {
        accessToken: "synthetic",
        providerSpecificData: { workspaceId: "workspace", codexFingerprintMode: "off" },
      },
      upstreamExtraHeaders: { vErSiOn: "0.159.2", "X-Example": "value" },
    });
    assert.equal(result.response.status, 403);
    assert.equal((await result.response.json()).error.code, "misalignment_policy_violation");
    assert.equal(sends, 1);
    assert.equal(captured?.get("version"), "0.159.2");
    assert.match(captured?.get("user-agent") || "", /^codex-cli\/0\.159\.2 /);
    assert.equal(captured?.get("x-example"), "value");
    assert.equal(captured?.get("chatgpt-account-id"), "workspace");
    assert.equal(captured?.get("session_id"), "session-1");
  } finally {
    globalThis.fetch = oldFetch;
    if (oldWs === undefined) delete process.env.OMNIROUTE_CODEX_WS_ENABLED;
    else process.env.OMNIROUTE_CODEX_WS_ENABLED = oldWs;
    clearCodexClientVersionCache();
    resetCodexClientVersionCacheForTests();
  }
});
