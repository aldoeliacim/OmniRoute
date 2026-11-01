import assert from "node:assert/strict";
import { mkdtempSync } from "node:fs";
import os from "node:os";
import path from "node:path";
import test from "node:test";

// New benign fixtures only; no provider traffic or historical request replay.
process.env.DATA_DIR = mkdtempSync(path.join(os.tmpdir(), "omr-safety-refresh-"));
process.env.API_KEY_SECRET = "synthetic-safety-refresh-fixture";
process.env.DISABLE_SQLITE_AUTO_BACKUP = "true";
const { shouldSkipCredentialRefresh } =
  await import("../../open-sse/handlers/chatCore/skipCredentialRefresh.ts");
const { handleChatCore } = await import("../../open-sse/handlers/chatCore.ts");
const { getExecutor } = await import("../../open-sse/executors/index.ts");
const { resetDbInstance } = await import("../../src/lib/db/core.ts");
const originalFetch = globalThis.fetch;
const originalFlag = process.env.PROVIDER_SAFETY_STOPS_TERMINAL;
const log = { debug() {}, info() {}, warn() {}, error() {} };
const safetyCodes = [
  "content_policy_violation",
  "misalignment_policy_violation",
  "provider_safety_rejection",
];

function jsonResponse(body: unknown, status = 403) {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "content-type": "application/json" },
  });
}

function setFlag(enabled: boolean) {
  if (enabled) process.env.PROVIDER_SAFETY_STOPS_TERMINAL = "true";
  else delete process.env.PROVIDER_SAFETY_STOPS_TERMINAL;
}

test.after(() => {
  globalThis.fetch = originalFetch;
  if (originalFlag === undefined) delete process.env.PROVIDER_SAFETY_STOPS_TERMINAL;
  else process.env.PROVIDER_SAFETY_STOPS_TERMINAL = originalFlag;
  resetDbInstance();
});

for (const enabled of [false, true]) {
  for (const code of safetyCodes) {
    test(`refresh guard: ${code}, terminal flag ${enabled}`, async () => {
      setFlag(enabled);
      for (const body of [{ error: { code } }, { response: { error: { code } } }]) {
        const response = jsonResponse(body);
        assert.equal(await shouldSkipCredentialRefresh("codex", response), true);
        assert.equal(response.bodyUsed, false);
        assert.deepEqual(await response.json(), body);
      }
    });
  }
}

test("refresh guard preserves auth precedence and does not infer refusal from prose", async () => {
  setFlag(true);
  for (const body of [
    { error: { code: "invalid_api_key" }, response: { error: { code: safetyCodes[0] } } },
    { error: { message: `Example: ${safetyCodes[0]}`, type: "authentication_error" } },
    { error: { code: [safetyCodes[0]] } },
    { error: { code: "permission_denied" } },
    null,
  ]) {
    assert.equal(await shouldSkipCredentialRefresh("openai", jsonResponse(body)), false);
  }
  assert.equal(
    await shouldSkipCredentialRefresh(
      "codex",
      jsonResponse({ error: { code: safetyCodes[0] } }, 401)
    ),
    false,
    "a 401 remains an authentication error"
  );
  assert.equal(
    await shouldSkipCredentialRefresh("openai", new Response("not JSON", { status: 403 })),
    false
  );
});

async function runNativeChat(options: {
  stream: boolean;
  status: number;
  errorBody: unknown;
  abort?: boolean;
}) {
  const executor = await getExecutor("openai");
  const originalRefresh = executor.refreshCredentials;
  const credentials = {
    accessToken: "synthetic-initial-token",
    apiKey: "synthetic-initial-key",
    providerSpecificData: {},
  };
  let refreshes = 0;
  let persisted = 0;
  let sends = 0;
  executor.refreshCredentials = async () => {
    refreshes += 1;
    return { accessToken: "synthetic-refreshed-token" };
  };
  globalThis.fetch = async () => {
    sends += 1;
    if (options.abort) throw new DOMException("Synthetic client cancellation", "AbortError");
    return jsonResponse(options.errorBody, options.status);
  };
  const body = {
    model: "gpt-4o-mini",
    messages: [{ role: "user", content: "Say hello." }],
    stream: options.stream,
  };
  try {
    const result = await handleChatCore({
      body: structuredClone(body),
      modelInfo: { provider: "openai", model: body.model, extendedContext: false },
      credentials,
      log,
      skipUpstreamRetry: true,
      onCredentialsRefreshed: async () => {
        persisted += 1;
      },
      clientRawRequest: {
        endpoint: "/v1/chat/completions",
        body: structuredClone(body),
        headers: new Headers({ accept: options.stream ? "text/event-stream" : "application/json" }),
      },
    } as Parameters<typeof handleChatCore>[0]);
    const responseBody = await result.response.text();
    return { result, responseBody, refreshes, persisted, sends, credentials };
  } finally {
    executor.refreshCredentials = originalRefresh;
    globalThis.fetch = originalFetch;
  }
}

for (const stream of [false, true]) {
  for (const enabled of [false, true]) {
    for (const code of safetyCodes) {
      test(`native chat stream=${stream}, flag=${enabled}: ${code} is never credential-replayed`, async () => {
        setFlag(enabled);
        const outcome = await runNativeChat({
          stream,
          status: 403,
          errorBody: {
            error: { code, type: "invalid_request_error", message: "Synthetic refusal" },
          },
        });
        assert.equal(outcome.refreshes, 0, "neither pipeline nor streaming recovery may refresh");
        assert.equal(outcome.persisted, 0);
        assert.equal(outcome.sends, 1, "one original upstream attempt, no credential replay");
        assert.equal(outcome.result.status, 403);
        assert.equal(outcome.credentials.accessToken, "synthetic-initial-token");
        // Default-off projection can already pass through the upstream JSON;
        // the flag's terminal-routing semantics are covered by combo-safety-stop.
        if (enabled) assert.match(outcome.responseBody, new RegExp(code));
      });
    }
  }

  test(`native chat stream=${stream}: ordinary authentication still refreshes`, async () => {
    setFlag(false);
    for (const status of [401, 403]) {
      const outcome = await runNativeChat({
        stream,
        status,
        errorBody: { error: { code: "invalid_api_key", message: "Synthetic invalid credential" } },
      });
      assert.ok(outcome.refreshes > 0);
      assert.equal(outcome.persisted, outcome.refreshes);
      assert.ok(outcome.sends > 1);
      assert.equal(outcome.result.status, status);
    }
  });

  test(`native chat stream=${stream}: quota and transient failures do not become auth refreshes`, async () => {
    setFlag(true);
    for (const [status, code] of [
      [429, "insufficient_quota"],
      [503, "server_error"],
    ] as const) {
      const outcome = await runNativeChat({ stream, status, errorBody: { error: { code } } });
      assert.equal(outcome.refreshes, 0);
      assert.equal(outcome.sends, 1);
      assert.equal(outcome.result.status, status);
    }
  });

  test(`native chat stream=${stream}: cancellation does not refresh or redispatch`, async () => {
    const outcome = await runNativeChat({ stream, status: 403, errorBody: {}, abort: true });
    assert.equal(outcome.refreshes, 0);
    assert.equal(outcome.persisted, 0);
    assert.equal(outcome.sends, 1);
    assert.equal(outcome.result.status, 499);
  });
}
