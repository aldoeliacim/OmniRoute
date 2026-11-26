import assert from "node:assert/strict";
import test from "node:test";
import {
  resetCodexClientVersionCacheForTests,
  clearCodexClientVersionCache,
} from "../../open-sse/config/codexClient.ts";
import { CodexExecutor } from "../../open-sse/executors/codex.ts";
import { fetchCodexDiscoveryModels } from "../../src/app/api/providers/[id]/models/discovery/codex.ts";

test("discovery and inference use the same latest version for an older caller", async () => {
  delete process.env.CODEX_CLIENT_VERSION;
  delete process.env.CODEX_USER_AGENT;
  resetCodexClientVersionCacheForTests();
  clearCodexClientVersionCache();
  const seen: string[] = [];
  await fetchCodexDiscoveryModels({
    accessToken: "synthetic-token",
    fetchImpl: async (url, init) => {
      if (url.includes("registry.npmjs.org"))
        return Response.json({ name: "@openai/codex", version: "0.172.0" });
      seen.push(new URL(url).searchParams.get("client_version") || "");
      seen.push(init.headers.Version);
      assert.match(init.headers["User-Agent"], /^codex-cli\/0\.172\.0 /);
      return Response.json({ models: [] });
    },
  });
  assert.deepEqual(seen, ["0.172.0", "0.172.0"]);
  const executor = new CodexExecutor();
  const originalFetch = globalThis.fetch;
  const originalWs = process.env.OMNIROUTE_CODEX_WS_ENABLED;
  let calls = 0;
  let sentHeaders: Headers | undefined;
  let sentBody: Record<string, unknown> | undefined;
  process.env.OMNIROUTE_CODEX_WS_ENABLED = "false";
  globalThis.fetch = async (_url, init) => {
    calls++;
    sentHeaders = new Headers(init?.headers);
    sentBody = JSON.parse(String(init?.body));
    return Response.json(
      { error: { code: "misalignment_policy_violation", message: "synthetic stop" } },
      { status: 403 }
    );
  };
  try {
    const result = await executor.execute({
      model: "gpt-5.5",
      body: {
        model: "gpt-5.5",
        input: [{ role: "user", content: "synthetic" }],
        prompt_cache_key: "session-1",
      },
      stream: false,
      clientHeaders: {
        version: "0.150.0",
        "user-agent": "codex_cli_rs/0.150.0",
        "session-id": "session-1",
      },
      credentials: {
        accessToken: "synthetic-token",
        providerSpecificData: { workspaceId: "synthetic-account", codexFingerprintMode: "off" },
      },
    });
    assert.equal(calls, 1);
    assert.equal(result.response.status, 403);
    assert.equal((await result.response.json()).error.code, "misalignment_policy_violation");
    assert.equal(sentHeaders?.get("version"), "0.172.0");
    assert.match(sentHeaders?.get("user-agent") || "", /^codex-cli\/0\.172\.0 /);
    assert.equal(sentHeaders?.get("authorization"), "Bearer synthetic-token");
    assert.equal(sentHeaders?.get("chatgpt-account-id"), "synthetic-account");
    assert.equal(sentHeaders?.get("session_id"), "session-1");
    assert.equal(sentBody?.prompt_cache_key, "session-1");
    assert.deepEqual(sentBody?.input, [
      { type: "message", role: "user", content: [{ type: "input_text", text: "synthetic" }] },
    ]);
  } finally {
    globalThis.fetch = originalFetch;
    if (originalWs === undefined) delete process.env.OMNIROUTE_CODEX_WS_ENABLED;
    else process.env.OMNIROUTE_CODEX_WS_ENABLED = originalWs;
    resetCodexClientVersionCacheForTests();
    clearCodexClientVersionCache();
  }
});
