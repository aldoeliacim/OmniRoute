import test from "node:test";
import assert from "node:assert/strict";
import fs from "node:fs";
import os from "node:os";
import path from "node:path";
import { _resetClaudeOauthUsageCooldown } from "../../open-sse/services/claudeUsageCooldown.ts";

// Reviewer LOW (coverage gap): the production reprobe closure in src/instrumentation-node.ts
// that calls `fetchAndPersistProviderLimits(..., "scheduled", { bypassSuccessCache: true })`
// had no test. The closure is now the exported `reprobeConnectionForRecovery`, and
// `registerNodejs` passes that same function to `initConnectionRecoveryScheduler`. This test
// drives the REAL export against an isolated DB and a synthetic Anthropic fetch, so a
// regression that drops `bypassSuccessCache` (or unwires the closure) fails here.

const dataDir = fs.mkdtempSync(path.join(os.tmpdir(), "omniroute-reprobe-wiring-"));
process.env.DATA_DIR = dataDir;
process.env.API_KEY_SECRET = "reprobe-wiring-test-secret";

const { createProviderConnection, deleteProviderConnection } = await import(
  "../../src/lib/db/providers.ts"
);
const { fetchAndPersistProviderLimits } = await import("../../src/lib/usage/providerLimits.ts");
const { resetDbInstance } = await import("../../src/lib/db/core.ts");
const { _resetClaudeUsagePollingState } = await import("../../open-sse/services/usage/claude.ts");
const { reprobeConnectionForRecovery } = await import("../../src/instrumentation-node.ts");

const OAUTH_URL = "https://api.anthropic.com/api/oauth/usage";
const originalFetch = globalThis.fetch;
const originalNow = Date.now;
const FIVE_MIN_MS = 5 * 60_000;
const BASE_CLOCK = Date.parse("2026-11-25T12:00:00.000Z");
let clock = BASE_CLOCK;
let liveCalls = 0;
let tokenSeq = 0;

function mockUpstream() {
  liveCalls = 0;
  globalThis.fetch = (async (input: unknown) => {
    if (String(input) === OAUTH_URL) {
      liveCalls += 1;
      return Response.json({
        five_hour: { utilization: 100, resets_at: "2099-09-10T14:00:00Z" },
        seven_day: { utilization: 40, resets_at: "2099-09-16T13:00:00Z" },
        cedar_ember: null,
        juniper_tide: null,
      });
    }
    return new Response(null, { status: 404 });
  }) as typeof fetch;
}

async function makeClaudeConnection(): Promise<string> {
  const conn = await createProviderConnection({
    provider: "claude",
    authType: "oauth",
    name: "reprobe-wiring",
    accessToken: `synthetic-access-token-reprobe-wiring-${++tokenSeq}`,
    refreshToken: "synthetic-refresh-token-reprobe-wiring",
    expiresAt: "2099-01-01T00:00:00Z",
    isActive: true,
  } as never);
  return String((conn as { id: string }).id);
}

test.beforeEach(() => {
  Date.now = () => clock;
  _resetClaudeUsagePollingState();
  _resetClaudeOauthUsageCooldown();
  mockUpstream();
});

test.afterEach(() => {
  Date.now = originalNow;
  globalThis.fetch = originalFetch;
  _resetClaudeOauthUsageCooldown();
});

test("RED-WIRE-STATIC: registerNodejs passes the exported closure to initConnectionRecoveryScheduler", () => {
  const src = fs.readFileSync(
    path.resolve(import.meta.dirname, "../../src/instrumentation-node.ts"),
    "utf8"
  );
  assert.match(
    src,
    /initConnectionRecoveryScheduler\(\{\s*reprobeConnection:\s*reprobeConnectionForRecovery,?\s*\}\)/,
    "the boot scheduler must be wired to the bypass closure, not an inline copy"
  );
});

test.after(() => {
  resetDbInstance();
});

test("RED-WIRE: the production reprobe closure bypasses the 15-min success cache (reaches Anthropic at +5 min)", async () => {
  const id = await makeClaudeConnection();
  await fetchAndPersistProviderLimits(id, "scheduled"); // first probe: live, populates the cache
  assert.equal(liveCalls, 1);

  clock += FIVE_MIN_MS;
  await reprobeConnectionForRecovery(id); // the exact closure wired into initConnectionRecoveryScheduler
  assert.equal(
    liveCalls,
    2,
    "the production reprobe closure must make a live call at +5 min (bypassSuccessCache: true)"
  );
  await deleteProviderConnection(id);
});

test("POSITIVE CONTROL-WIRE: a default scheduled probe at +5 min is still cache-served (the bypass is specific to the closure)", async () => {
  const id = await makeClaudeConnection();
  await fetchAndPersistProviderLimits(id, "scheduled");
  clock += FIVE_MIN_MS;
  await fetchAndPersistProviderLimits(id, "scheduled");
  assert.equal(liveCalls, 1, "without the closure's bypass the 15-min cache must still serve the probe");
  await deleteProviderConnection(id);
});
