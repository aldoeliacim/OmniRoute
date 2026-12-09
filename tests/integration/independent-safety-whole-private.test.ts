import test from "node:test";
import assert from "node:assert/strict";
process.env.REQUIRE_API_KEY = "false";
process.env.API_KEY_SECRET = "synthetic-test-only";
process.env.OMNIROUTE_CODEX_WS_ENABLED = "false";
process.env.PROVIDER_SAFETY_STOPS_TERMINAL = "true";
const { initTranslators } = await import("../../open-sse/translator/index.ts").then((s) => {
  const e = "default";
  return s[e] && typeof s[e] == "object" && "__esModule" in s[e] ? s[e] : s;
});
const db = await import("../../src/lib/db/providers.ts").then((s) => {
  const e = "default";
  return s[e] && typeof s[e] == "object" && "__esModule" in s[e] ? s[e] : s;
});
const core = await import("../../src/lib/db/core.ts").then((s) => {
  const e = "default";
  return s[e] && typeof s[e] == "object" && "__esModule" in s[e] ? s[e] : s;
});
const { handleChat } = await import("../../src/sse/handlers/chat.ts").then((s) => {
  const e = "default";
  return s[e] && typeof s[e] == "object" && "__esModule" in s[e] ? s[e] : s;
});
const { setSafeOutboundPinnedFetchTestOverride } =
  await import("../../src/shared/network/safeOutboundFetch.ts").then((s) => {
    const e = "default";
    return s[e] && typeof s[e] == "object" && "__esModule" in s[e] ? s[e] : s;
  });
const dns = await import("node:dns").then((s) => {
  const e = "default";
  return s[e] && typeof s[e] == "object" && "__esModule" in s[e] ? s[e] : s;
});
const { mock } = await import("node:test").then((s) => {
  const e = "default";
  return s[e] && typeof s[e] == "object" && "__esModule" in s[e] ? s[e] : s;
});
test("whole chat handler does not send safety stop to another synthetic account", async () => {
  initTranslators();
  const a = await db.createProviderConnection({
    provider: "codex",
    name: "one",
    authType: "oauth",
    accessToken: "synthetic-one",
    isActive: true,
    priority: 1,
    providerSpecificData: { codexFingerprintMode: "off" },
  });
  const b = await db.createProviderConnection({
    provider: "codex",
    name: "two",
    authType: "oauth",
    accessToken: "synthetic-two",
    isActive: true,
    priority: 2,
    providerSpecificData: { codexFingerprintMode: "off" },
  });
  const prev = globalThis.fetch;
  let post = 0;
  const lookup = mock.method(dns.default.promises, "lookup", async () => [
    { address: "8.8.8.8", family: 4 },
  ]);
  setSafeOutboundPinnedFetchTestOverride(
    () => async () => Response.json({ name: "@openai/codex", version: "0.199.0" })
  );
  globalThis.fetch = async (input) => {
    const host = new URL(String(input)).hostname;
    if (host !== "chatgpt.com") throw new Error("unexpected host " + host);
    post++;
    return Response.json(
      {
        error: {
          message: "synthetic stop",
          type: "invalid_request_error",
          code: "misalignment_policy_violation",
        },
      },
      { status: 403 }
    );
  };
  try {
    const body = {
      model: "codex/gpt-5.5",
      stream: false,
      input: [
        { type: "message", role: "user", content: [{ type: "input_text", text: "synthetic" }] },
      ],
    };
    const response = await handleChat(
      new Request("http://localhost/v1/responses", {
        method: "POST",
        headers: { "content-type": "application/json" },
        body: JSON.stringify(body),
      })
    );
    const text = await response.text();
    const x = await db.getProviderConnectionById(a.id);
    const y = await db.getProviderConnectionById(b.id);
    console.log(
      "handler receipt",
      JSON.stringify({
        status: response.status,
        posts: post,
        codePresent: text.includes("misalignment_policy_violation"),
        accountStates: [
          { active: x?.isActive, status: x?.testStatus },
          { active: y?.isActive, status: y?.testStatus },
        ],
      })
    );
    assert.equal(post, 1);
    assert.equal(response.status, 403);
    assert.match(text, /misalignment_policy_violation/);
    assert.equal(x?.isActive, true);
    assert.equal(y?.isActive, true);
  } finally {
    globalThis.fetch = prev;
    lookup.mock.restore();
    setSafeOutboundPinnedFetchTestOverride(void 0);
    core.resetDbInstance();
  }
});
