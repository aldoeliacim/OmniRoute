import assert from "node:assert/strict";
import test from "node:test";
import {
  clearCodexClientVersionCache,
  resolveCodexClientVersion,
  DEFAULT_CODEX_CLIENT_VERSION,
} from "../../open-sse/config/codexClient.ts";

test("discovery snapshots one version for query and headers even if cache changes during construction", async () => {
  const client = await import("../../open-sse/config/codexClient.ts");
  const discovery = await import("../../src/app/api/providers/[id]/models/discovery/codex.ts");
  client.clearCodexClientVersionCache();
  client.resetCodexClientVersionCacheForTests();
  let reads = 0;
  const original = Date.now;
  try {
    Date.now = () => {
      if (++reads === 5) client.seedCodexClientVersionCache("0.199.0");
      return 1000000000;
    };
    const seen: string[] = [];
    await discovery.fetchCodexDiscoveryModels({
      accessToken: "synthetic",
      fetchImpl: async (url, init) => {
        if (url.includes("registry.npmjs.org"))
          return Response.json({ name: "@openai/codex", version: "0.172.0" });
        seen.push(new URL(url).searchParams.get("client_version") || "", init.headers.Version);
        return Response.json({ models: [] });
      },
    });
    assert.equal(seen.length, 2);
    assert.equal(seen[0], seen[1]);
  } finally {
    Date.now = original;
    client.clearCodexClientVersionCache();
    client.resetCodexClientVersionCacheForTests();
  }
});

test("release metadata admits only bounded canonical stable versions and explicit stable flags", async () => {
  const invalid = [
    {
      tag_name: "rust-v99999999999999999999999999999999999999.01.0",
      draft: false,
      prerelease: false,
    },
    { tag_name: "rust-v0.172.0", draft: false },
    { tag_name: "rust-v0.172.0", prerelease: false },
    { tag_name: "rust-v0.172.0", draft: false, prerelease: "false" },
    { tag_name: "rust-v0.172.0-beta.1", draft: false, prerelease: false },
    { tag_name: "rust-v00.172.0", draft: false, prerelease: false },
  ];
  for (const payload of invalid) {
    clearCodexClientVersionCache();
    assert.equal(
      await resolveCodexClientVersion(async () => Response.json(payload)),
      DEFAULT_CODEX_CLIENT_VERSION,
      JSON.stringify(payload)
    );
  }
  clearCodexClientVersionCache();
  assert.equal(
    await resolveCodexClientVersion(async () =>
      Response.json({ tag_name: "rust-v0.172.0", draft: false, prerelease: false })
    ),
    "0.172.0"
  );
  clearCodexClientVersionCache();
});
