import test from "node:test";
import assert from "node:assert/strict";
import fs from "node:fs";
import os from "node:os";
import path from "node:path";
import { _resetClaudeOauthUsageCooldown } from "../../open-sse/services/claudeUsageCooldown.ts";

// End-to-end (bug 1). The scheduled Claude weekly re-probe goes through
// `fetchAndPersistProviderLimits(connectionId, "scheduled", { bypassSuccessCache: true })`,
// the same entry the scheduler's reprobe closure uses. After a live probe is cached, a scheduled
// probe at +5 min must reach Anthropic. A default "scheduled" probe at the same instant must
// still be served from the 15-min success cache (no behaviour change for other callers).

const dataDir = fs.mkdtempSync(path.join(os.tmpdir(), "omniroute-reprobe-e2e-"));
process.env.DATA_DIR = dataDir;
process.env.API_KEY_SECRET = "reprobe-e2e-test-secret";

const { createProviderConnection, deleteProviderConnection } =
  await import("../../src/lib/db/providers.ts");
const { fetchAndPersistProviderLimits } = await import("../../src/lib/usage/providerLimits.ts");
const { resetDbInstance } = await import("../../src/lib/db/core.ts");
const { _resetClaudeUsagePollingState } = await import("../../open-sse/services/usage/claude.ts");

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
    name: "reprobe-e2e",
    accessToken: `synthetic-access-token-reprobe-e2e-${++tokenSeq}`,
    refreshToken: "synthetic-refresh-token-reprobe-e2e",
    expiresAt: "2099-01-01T00:00:00Z",
    isActive: true,
  } as never);
  return String((conn as { id: string }).id);
}

test.beforeEach(() => {
  Date.now = () => clock;
  _resetClaudeOauthUsageCooldown();
  mockUpstream();
});

test.afterEach(async () => {
  Date.now = originalNow;
  globalThis.fetch = originalFetch;
  _resetClaudeOauthUsageCooldown();
});

test.after(() => {
  resetDbInstance();
});

test("RED-1 e2e: scheduled reprobe at +5 min reaches Anthropic through fetchAndPersistProviderLimits", async () => {
  const id = await makeClaudeConnection();
  await fetchAndPersistProviderLimits(id, "scheduled"); // first probe: live + cached
  assert.equal(liveCalls, 1);

  clock += FIVE_MIN_MS;
  await fetchAndPersistProviderLimits(id, "scheduled", { bypassSuccessCache: true });
  assert.equal(liveCalls, 2, "scheduled reprobe at +5 min must make a live call");
  await deleteProviderConnection(id);
});

test("POSITIVE CONTROL e2e: default scheduled probe at +5 min is still served from cache", async () => {
  const id = await makeClaudeConnection();
  await fetchAndPersistProviderLimits(id, "scheduled");
  clock += FIVE_MIN_MS;
  await fetchAndPersistProviderLimits(id, "scheduled");
  assert.equal(liveCalls, 1, "non-bypass scheduled probes keep the 15-min cache");
  await deleteProviderConnection(id);
});
