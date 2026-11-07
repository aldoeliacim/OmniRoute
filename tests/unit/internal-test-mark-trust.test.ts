// The internal-test mark grants a live model test its bypasses (connection cooldown, circuit
// breaker, quota policy). Only OmniRoute's own self-loop calls may carry it: a client that
// sets the header itself must be treated as an ordinary request.
import test from "node:test";
import assert from "node:assert/strict";
import fs from "node:fs";
import os from "node:os";
import path from "node:path";

const TEST_DATA_DIR = fs.mkdtempSync(path.join(os.tmpdir(), "omniroute-internal-mark-trust-"));
process.env.DATA_DIR = TEST_DATA_DIR;

const core = await import("../../src/lib/db/core.ts");
const providersDb = await import("../../src/lib/db/providers.ts");
const chatRoute = await import("../../src/app/api/v1/chat/completions/route.ts");
const { resolveSelfLoopBearer, trustedInternalTestMark } =
  await import("../../src/shared/middleware/chatAdmissionIdentity.ts");
const { applyClineAuthHeaders } = await import("../../src/shared/utils/clineAuth.ts");
const { buildClientRawRequest } = await import("../../src/sse/handlers/chat/clientRawRequest.ts");
const { SELF_HOP_HEADER, ownListenerSelfHopToken } =
  await import("../../open-sse/utils/selfHop.ts");
const { resetAllCircuitBreakers } = await import("../../src/shared/utils/circuitBreaker.ts");

const originalFetch = globalThis.fetch;

test.after(() => {
  globalThis.fetch = originalFetch;
  resetAllCircuitBreakers();
  core.resetDbInstance();
  fs.rmSync(TEST_DATA_DIR, { recursive: true, force: true, maxRetries: 5, retryDelay: 100 });
});

function liveTestRequest(authorization?: string) {
  return new Request("http://localhost/v1/chat/completions", {
    method: "POST",
    headers: {
      "Content-Type": "application/json",
      "X-Internal-Test": "combo-health-check",
      ...(authorization ? { Authorization: authorization } : {}),
    },
    body: JSON.stringify({
      model: "openai/gpt-4.1",
      messages: [{ role: "user", content: "Reply with OK only." }],
      max_tokens: 16,
      stream: false,
    }),
  });
}

test("the mark is honoured only with the self-loop bearer", () => {
  const headers = (entries: Record<string, string>) => (name: string) => entries[name] ?? null;
  const own = `Bearer ${resolveSelfLoopBearer()}`;

  assert.equal(
    trustedInternalTestMark(
      headers({ "x-internal-test": "combo-health-check", authorization: own })
    ),
    "combo-health-check"
  );
  assert.equal(trustedInternalTestMark(headers({ "x-internal-test": "combo-health-check" })), null);
  assert.equal(
    trustedInternalTestMark(
      headers({ "x-internal-test": "combo-health-check", authorization: "Bearer sk-someone-else" })
    ),
    null
  );
});

test("a client that sets the mark itself gets no bypass of a cooled-down connection", async () => {
  await providersDb.createProviderConnection({
    provider: "openai",
    authType: "apikey",
    name: "openai-cooled-down",
    apiKey: "sk-cooled-down",
    isActive: true,
    testStatus: "credits_exhausted",
    rateLimitedUntil: new Date(Date.now() + 60_000).toISOString(),
  });
  const upstream: string[] = [];
  globalThis.fetch = (async (url: string | URL) => {
    upstream.push(String(url));
    return Response.json({ choices: [{ message: { role: "assistant", content: "OK" } }] });
  }) as typeof fetch;

  const spoofed = await chatRoute.POST(liveTestRequest());
  assert.equal(spoofed.status, 503);
  assert.equal(upstream.length, 0, "a spoofed mark must not reach the cooled-down connection");

  const own = await chatRoute.POST(liveTestRequest(`Bearer ${resolveSelfLoopBearer()}`));
  assert.equal(own.status, 200);
  assert.equal(upstream.length, 1, "OmniRoute's own live test still bypasses the cooldown");
});

test("a spoofed mark never reaches downstream readers such as the Cline client type", () => {
  const body = { model: "cline/x", messages: [] };
  const spoofed = buildClientRawRequest(liveTestRequest(), body);
  const own = buildClientRawRequest(liveTestRequest(`Bearer ${resolveSelfLoopBearer()}`), body);

  assert.equal(spoofed.headers["x-internal-test"], undefined);
  assert.equal(own.headers["x-internal-test"], "combo-health-check");
  const clientType = (headers: Record<string, string>) =>
    applyClineAuthHeaders({}, { apiKey: "token" }, "token", headers, false)["X-CLIENT-TYPE"];
  assert.equal(clientType(spoofed.headers), "omniroute");
  assert.equal(clientType(own.headers), "omniroute-internal-health-check");
});

test("a fetch to this listener carrying the per-process self-hop token is OmniRoute's own", () => {
  const headers = (entries: Record<string, string>) => (name: string) => entries[name] ?? null;
  assert.equal(
    trustedInternalTestMark(
      headers({
        "x-internal-test": "combo-health-check",
        [SELF_HOP_HEADER]: ownListenerSelfHopToken(),
      })
    ),
    "combo-health-check"
  );
  assert.equal(
    trustedInternalTestMark(
      headers({ "x-internal-test": "combo-health-check", [SELF_HOP_HEADER]: "forged" })
    ),
    null
  );
});
