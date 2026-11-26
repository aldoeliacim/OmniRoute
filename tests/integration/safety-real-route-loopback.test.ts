import test from "node:test";
import assert from "node:assert/strict";
import { createServer } from "node:http";
import { once } from "node:events";
import dns from "node:dns";
import { mock } from "node:test";

process.env.REQUIRE_API_KEY = "false";
process.env.API_KEY_SECRET = "synthetic-test-only";
process.env.OMNIROUTE_CODEX_WS_ENABLED = "false";
process.env.PROVIDER_SAFETY_STOPS_TERMINAL = "true";
const { initTranslators } = await import("../../open-sse/translator/index.ts");
const db = await import("../../src/lib/db/providers.ts");
const { handleChat } = await import("../../src/sse/handlers/chat.ts");
const { PROVIDERS } = await import("../../open-sse/config/constants.ts");
const { CodexExecutor } = await import("../../open-sse/executors/codex.ts");
const { getCircuitBreaker } = await import("../../src/shared/utils/circuitBreaker.ts");
const { getProviderBreakerState, getRuntimeProviderProfile } =
  await import("../../open-sse/services/accountFallback.ts");
const { setSafeOutboundPinnedFetchTestOverride } =
  await import("../../src/shared/network/safeOutboundFetch.ts");
initTranslators();
const lookup = mock.method(
  dns.promises,
  "lookup",
  async () => [{ address: "8.8.8.8", family: 4 }] as never
);
setSafeOutboundPinnedFetchTestOverride(
  () => async () => Response.json({ name: "@openai/codex", version: "0.199.0" })
);

test("33 safety responses across real Codex routes use one loopback dispatch", async () => {
  let sends = 0;
  const bodies: string[] = [];
  let responseStatus = 403;
  let responseBody = JSON.stringify({
    error: { code: "misalignment_policy_violation", message: "synthetic" },
  });
  const marker = "synthetic-header";
  const identities: string[] = [];
  const refresh = mock.method(CodexExecutor.prototype, "refreshCredentials");
  const execute = mock.method(CodexExecutor.prototype, "execute");
  const server = createServer((req, res) => {
    sends++;
    let body = "";
    req.setEncoding("utf8");
    req.on("data", (chunk) => {
      body += chunk;
    });
    req.on("end", () => {
      bodies.push(body);
      res.writeHead(responseStatus, {
        "content-type": "application/json",
        "x-synthetic-marker": marker,
      });
      res.end(responseBody);
    });
  });
  server.listen(0, "127.0.0.1");
  await once(server, "listening");
  const address = server.address();
  assert.ok(address && typeof address !== "string");
  const config = PROVIDERS.codex;
  const old = config.baseUrl;
  config.baseUrl = `http://127.0.0.1:${address.port}/responses`;
  const a = await db.createProviderConnection({
    provider: "codex",
    name: "loop-a",
    authType: "oauth",
    accessToken: "synthetic-a",
    isActive: true,
    priority: 1,
    providerSpecificData: { codexFingerprintMode: "off" },
  });
  const b = await db.createProviderConnection({
    provider: "codex",
    name: "loop-b",
    authType: "oauth",
    accessToken: "synthetic-b",
    isActive: true,
    priority: 2,
    providerSpecificData: { codexFingerprintMode: "off" },
  });
  const profile = await getRuntimeProviderProfile("codex");
  const breaker = getCircuitBreaker("codex", {
    failureThreshold: profile.failureThreshold,
    resetTimeout: profile.resetTimeoutMs,
  });
  const originalGetStatus = breaker.getStatus.bind(breaker);
  const breakerBefore = structuredClone(originalGetStatus());
  const providerBefore = structuredClone(getProviderBreakerState("codex"));
  const accountBefore = [
    await db.getProviderConnectionById(a.id),
    await db.getProviderConnectionById(b.id),
  ];
  try {
    for (let i = 0; i < 33; i++) {
      const stream = (i & 1) !== 0;
      const responses = (i & 2) !== 0;
      const endpoint = responses ? "responses" : "chat/completions";
      const body = responses
        ? {
            model: "codex/gpt-5.5",
            stream,
            input: [
              {
                type: "message",
                role: "user",
                content: [{ type: "input_text", text: `synthetic-${i}` }],
              },
            ],
          }
        : {
            model: "codex/gpt-5.5",
            stream,
            messages: [{ role: "user", content: `synthetic-${i}` }],
          };
      const before = sends;
      const response = await handleChat(
        new Request(`http://localhost/v1/${endpoint}`, {
          method: "POST",
          headers: { "content-type": "application/json" },
          body: JSON.stringify(body),
        })
      );
      await response.text();
      assert.equal(response.status, 403, `request ${i}`);
      assert.equal(sends, before + 1, `request ${i} must not replay`);
      assert.equal(execute.mock.callCount(), i + 1);
      const call = execute.mock.calls[i];
      assert.ok(call);
      identities.push(String(call.arguments[0].credentials.connectionId));
      assert.equal(identities[i], a.id, "same account must own each attempt");
      assert.equal(refresh.mock.callCount(), 0, "no refresh codepath");
      assert.equal((await db.getProviderConnectionById(a.id))?.isActive, true);
      assert.equal((await db.getProviderConnectionById(b.id))?.isActive, true);
    }
    assert.equal(bodies.length, 33);
    assert.deepEqual(getCircuitBreaker("codex").getStatus(), breakerBefore);
    assert.deepEqual(getProviderBreakerState("codex"), providerBefore);
    assert.deepEqual(
      [await db.getProviderConnectionById(a.id), await db.getProviderConnectionById(b.id)],
      accountBefore
    );
    for (const status of [401, 403, 429]) {
      responseStatus = status;
      responseBody = `{"error":{"code":"ordinary_${status}","message":"synthetic ${status}"}}`;
      const before = sends;
      const result = await new CodexExecutor().execute({
        model: "gpt-5.5",
        body: { model: "gpt-5.5", input: "synthetic" },
        stream: false,
        credentials: {
          accessToken: "synthetic-a",
          connectionId: a.id,
          providerSpecificData: { codexFingerprintMode: "off" },
        },
      });
      assert.equal(result.response.status, status);
      assert.equal(await result.response.text(), responseBody);
      assert.equal(result.response.headers.get("x-synthetic-marker"), marker);
      if (status !== 429) assert.equal(sends, before + 1);
    }
  } finally {
    refresh.mock.restore();
    execute.mock.restore();
    config.baseUrl = old;
    await db.updateProviderConnection(a.id, { isActive: false });
    await db.updateProviderConnection(b.id, { isActive: false });
    server.closeAllConnections();
    await new Promise<void>((resolve, reject) => server.close((e) => (e ? reject(e) : resolve())));
    lookup.mock.restore();
    setSafeOutboundPinnedFetchTestOverride(undefined);
  }
});
