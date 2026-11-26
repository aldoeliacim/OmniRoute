import assert from "node:assert/strict";
import dns from "node:dns";
import test, { mock } from "node:test";
import { setSafeOutboundPinnedFetchTestOverride } from "../../src/shared/network/safeOutboundFetch.ts";
import {
  clearCodexClientVersionCache,
  resetCodexClientVersionCacheForTests,
} from "../../open-sse/config/codexClient.ts";
import { CodexExecutor } from "../../open-sse/executors/codex.ts";
import { fetchCodexDiscoveryModels } from "../../src/app/api/providers/[id]/models/discovery/codex.ts";

test("npm refusal waits for a valid GitHub release before executor and discovery dispatch", async () => {
  clearCodexClientVersionCache();
  resetCodexClientVersionCacheForTests();
  const oldFetch = globalThis.fetch,
    oldWs = process.env.OMNIROUTE_CODEX_WS_ENABLED;
  process.env.OMNIROUTE_CODEX_WS_ENABLED = "false";
  const lookup = mock.method(
    dns.promises,
    "lookup",
    async () => [{ address: "8.8.8.8", family: 4 }] as never
  );
  const entered = Promise.withResolvers<void>(),
    release = Promise.withResolvers<void>();
  const urls: string[] = [];
  let github = 0,
    registry = 0,
    inference: Headers | undefined,
    discovery: Headers | undefined,
    query = "";
  setSafeOutboundPinnedFetchTestOverride(
    () =>
      (async (url) => {
        assert.match(String(url), /registry\.npmjs\.org/);
        registry++;
        return new Response(null, { status: 503 });
      }) as typeof fetch
  );
  globalThis.fetch = async (url, init) => {
    urls.push(String(url));
    if (String(url).includes("api.github.com")) {
      github++;
      entered.resolve();
      await release.promise;
      return Response.json({ tag_name: "rust-v0.199.0", draft: false, prerelease: false });
    }
    inference = new Headers(init?.headers);
    return Response.json({ error: { code: "synthetic", message: "synthetic" } }, { status: 403 });
  };
  try {
    const pending = new CodexExecutor().execute({
      model: "gpt-5.5",
      body: { model: "gpt-5.5", input: [] },
      stream: false,
      credentials: {
        accessToken: "synthetic",
        providerSpecificData: { codexFingerprintMode: "off" },
      },
    });
    await Promise.race([entered.promise, new Promise<void>((resolve) => setTimeout(resolve, 150))]);
    const sentBeforeRelease = !!inference;
    release.resolve();
    const result = await pending;
    await fetchCodexDiscoveryModels({
      accessToken: "synthetic",
      fetchImpl: async (url, init) => {
        if (url.includes("registry.npmjs.org")) {
          registry++;
          return new Response(null, { status: 503 });
        }
        query = new URL(url).searchParams.get("client_version") || "";
        discovery = new Headers(init.headers);
        return Response.json({ models: [] });
      },
    });
    assert.equal(sentBeforeRelease, false);
    assert.equal(github, 1);
    assert.equal(registry, 1);
    assert.equal(result.response.status, 403);
    assert.equal(inference?.get("version"), "0.199.0");
    assert.match(inference?.get("user-agent") || "", /^codex-cli\/0\.199\.0 /);
    assert.equal(query, "0.199.0");
    assert.equal(discovery?.get("version"), query);
    assert.match(discovery?.get("user-agent") || "", /^codex-cli\/0\.199\.0 /);
  } finally {
    release.resolve();
    globalThis.fetch = oldFetch;
    lookup.mock.restore();
    setSafeOutboundPinnedFetchTestOverride(undefined);
    if (oldWs === undefined) delete process.env.OMNIROUTE_CODEX_WS_ENABLED;
    else process.env.OMNIROUTE_CODEX_WS_ENABLED = oldWs;
    clearCodexClientVersionCache();
    resetCodexClientVersionCacheForTests();
  }
});
