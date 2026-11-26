import assert from "node:assert/strict";
import test, { mock } from "node:test";
import dns from "node:dns";
import { setSafeOutboundPinnedFetchTestOverride } from "../../src/shared/network/safeOutboundFetch.ts";
import { CodexExecutor } from "../../open-sse/executors/codex.ts";
import {
  clearCodexClientVersionCache,
  resetCodexClientVersionCacheForTests,
} from "../../open-sse/config/codexClient.ts";

test("cold inference obtains available registry version before its first dispatch", async () => {
  clearCodexClientVersionCache();
  resetCodexClientVersionCacheForTests();
  const old = globalThis.fetch;
  const oldWs = process.env.OMNIROUTE_CODEX_WS_ENABLED;
  let registry = 0;
  let inference = 0;
  let observed = "";
  process.env.OMNIROUTE_CODEX_WS_ENABLED = "false";
  const lookup = mock.method(
    dns.promises,
    "lookup",
    async () => [{ address: "8.8.8.8", family: 4 }] as never
  );
  setSafeOutboundPinnedFetchTestOverride((address, family) => {
    assert.equal(address, "8.8.8.8");
    assert.equal(family, 4);
    return (async (url) => {
      assert.match(String(url), /^https:\/\/registry\.npmjs\.org\//);
      registry++;
      return Response.json({ name: "@openai/codex", version: "0.172.0" });
    }) as typeof fetch;
  });
  globalThis.fetch = async (url, init) => {
    assert.match(String(url), /^https:\/\/chatgpt\.com\/backend-api\/codex\//);
    inference++;
    observed = new Headers(init?.headers).get("version") || "";
    return Response.json(
      { error: { code: "misalignment_policy_violation", message: "synthetic" } },
      { status: 403 }
    );
  };
  try {
    const result = await new CodexExecutor().execute({
      model: "gpt-5.5",
      body: { model: "gpt-5.5", input: [{ role: "user", content: "synthetic" }] },
      stream: false,
      clientHeaders: { version: "0.150.0" },
      credentials: {
        accessToken: "synthetic",
        providerSpecificData: { codexFingerprintMode: "off" },
      },
    });
    assert.equal(result.response.status, 403);
    assert.equal(inference, 1);
    assert.equal(registry, 1);
    assert.equal(observed, "0.172.0");
  } finally {
    globalThis.fetch = old;
    lookup.mock.restore();
    setSafeOutboundPinnedFetchTestOverride(undefined);
    if (oldWs === undefined) delete process.env.OMNIROUTE_CODEX_WS_ENABLED;
    else process.env.OMNIROUTE_CODEX_WS_ENABLED = oldWs;
    clearCodexClientVersionCache();
    resetCodexClientVersionCacheForTests();
  }
});

test("cold concurrent inference shares refresh and one cancellation does not retire it", async () => {
  clearCodexClientVersionCache();
  resetCodexClientVersionCacheForTests();
  const old = globalThis.fetch;
  const oldWs = process.env.OMNIROUTE_CODEX_WS_ENABLED;
  process.env.OMNIROUTE_CODEX_WS_ENABLED = "false";
  const lookup = mock.method(
    dns.promises,
    "lookup",
    async () => [{ address: "8.8.8.8", family: 4 }] as never
  );
  let enter!: () => void;
  const entered = new Promise<void>((resolve) => {
    enter = resolve;
  });
  let release!: () => void;
  const gate = new Promise<void>((resolve) => {
    release = resolve;
  });
  let registry = 0;
  const versions: string[] = [];
  setSafeOutboundPinnedFetchTestOverride(
    () =>
      (async () => {
        registry++;
        enter();
        await gate;
        return Response.json({ name: "@openai/codex", version: "0.172.0" });
      }) as typeof fetch
  );
  globalThis.fetch = async (_url, init) => {
    versions.push(new Headers(init?.headers).get("version") || "");
    return Response.json({ ok: true });
  };
  const controller = new AbortController();
  const request = {
    model: "gpt-5.5",
    body: { model: "gpt-5.5", input: [] },
    stream: false,
    credentials: {
      accessToken: "synthetic",
      providerSpecificData: { codexFingerprintMode: "off" },
    },
  };
  try {
    const first = new CodexExecutor().execute({ ...request, signal: controller.signal });
    const second = new CodexExecutor().execute(request);
    await entered;
    controller.abort();
    await assert.rejects(first, { name: "AbortError" });
    assert.deepEqual(versions, []);
    release();
    await second;
    assert.equal(registry, 1);
    assert.deepEqual(versions, ["0.172.0"]);
  } finally {
    release();
    globalThis.fetch = old;
    lookup.mock.restore();
    setSafeOutboundPinnedFetchTestOverride(undefined);
    if (oldWs === undefined) delete process.env.OMNIROUTE_CODEX_WS_ENABLED;
    else process.env.OMNIROUTE_CODEX_WS_ENABLED = oldWs;
    clearCodexClientVersionCache();
    resetCodexClientVersionCacheForTests();
  }
});
