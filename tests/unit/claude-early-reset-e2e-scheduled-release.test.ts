// REVIEW E2E (disposable copy, ADAPTED: reprobe steps use bypassSuccessCache as the scheduler does). Real DB (isolated DATA_DIR), real fetchAndPersistProviderLimits("scheduled"),
// real getClaudeUsage, synthetic Anthropic fetch, pinned Date. No network, no provider traffic.
import test from "node:test";
import assert from "node:assert/strict";
import fs from "node:fs";
import path from "node:path";

const DIR = fs.mkdtempSync(path.join(process.env.TMPDIR || "/tmp", "review-e2e-"));
process.env.DATA_DIR = DIR;
process.env.API_KEY_SECRET = "review-secret";
process.env.NODE_ENV = "test";

const core = await import("../../src/lib/db/core.ts");
const providersDb = await import("../../src/lib/db/providers.ts");
const claude = await import("../../open-sse/services/usage/claude.ts");
const claudeCooldown = await import("../../open-sse/services/claudeUsageCooldown.ts");
const providerLimits = await import("../../src/lib/usage/providerLimits.ts");

const RealDate = Date;
class PinnedDate extends RealDate {
  constructor(...args: unknown[]) {
    if (args.length === 0) super(clock);
    else super(...(args as [number]));
  }
  static now() { return clock; }
}
const originalFetch = globalThis.fetch;
let clock = Date.parse("2026-11-25T12:00:00.000Z");
let liveCalls = 0;
let weeklyResetAt = "";

function usageBody(weeklyUtil: number, weeklyResets: string) {
  return {
    five_hour: { utilization: 5, resets_at: new Date(clock + 3_600_000).toISOString() },
    seven_day: { utilization: weeklyUtil, resets_at: weeklyResets },
  };
}

test("E2E scheduled probe: cache-served within TTL, live after TTL, then release gate", async () => {
  (globalThis as { Date: unknown }).Date = PinnedDate;
  core.resetDbInstance();
  fs.rmSync(DIR, { recursive: true, force: true });
  fs.mkdirSync(DIR, { recursive: true });
  claude._resetClaudeUsagePollingState?.();
  claudeCooldown._resetClaudeOauthUsageCooldown?.();
  weeklyResetAt = new Date(clock + 3 * 86_400_000).toISOString();
  let weeklyUtilNow = 100;
  globalThis.fetch = (async (input: RequestInfo | URL) => {
    const url = String(input);
    if (url.includes("api.anthropic.com/api/oauth/usage")) {
      liveCalls += 1;
      return new Response(JSON.stringify(usageBody(weeklyUtilNow, weeklyResetAt)), { status: 200, headers: { "content-type": "application/json" } });
    }
    return new Response("{}", { status: 404 });
  }) as typeof fetch;

  const created = (await providersDb.createProviderConnection({
    provider: "claude", authType: "oauth", accessToken: "synthetic-token-e2e", refreshToken: "synthetic-refresh-e2e",
    testStatus: "unavailable", isActive: true,
    lastError: "This request would exceed your account's rate limit for the week (weekly quota).",
    lastErrorAt: new Date(clock - 120_000).toISOString(), lastErrorType: "quota_exhausted",
    lastErrorSource: "executor", errorCode: 429, rateLimitedUntil: weeklyResetAt, backoffLevel: 2,
  })) as { id: string };
  const id = created.id;

  const snap = (label: string) => {
    const r = core.getDbInstance().prepare("SELECT window_key AS w, previous_remaining_percentage AS p, new_remaining_percentage AS n, observed_at AS o FROM provider_quota_reset_events WHERE connection_id = ?").all(id);
    const c = providersDb.getProviderConnectionById(id);
    return Promise.resolve(c).then((row: { testStatus?: string | null } | null) => console.log(JSON.stringify({ label, clock: new Date(clock).toISOString(), live: liveCalls, testStatus: row?.testStatus, rateLimitedUntil: row?.rateLimitedUntil ?? null, events: r })));
  };
  // Step 1: first scheduled probe is a live fetch (no cache yet). Weekly still exhausted.
  await providerLimits.fetchAndPersistProviderLimits(id, "scheduled");
  const callsAfterFirst = liveCalls;
  await snap("after step1 live");

  // Step 2: out-of-band reset happens at the account; the scheduler's reprobe fires 5 min later.
  // The reprobe closure passes bypassSuccessCache (src/instrumentation-node.ts), so it must go live.
  clock += 5 * 60_000; weeklyUtilNow = 7;
  await providerLimits.fetchAndPersistProviderLimits(id, "scheduled", { bypassSuccessCache: true });
  const liveAfterFiveMin = liveCalls;
  await snap("after step2 +5m reprobe");

  // Step 3: next reprobe at +10 min (still on the 5-min reprobe cadence) must also go live.
  clock += 5 * 60_000;
  await providerLimits.fetchAndPersistProviderLimits(id, "scheduled", { bypassSuccessCache: true });
  const liveAfterTenMin = liveCalls;
  await snap("after step3 +10m reprobe");

  // Step 4: a DEFAULT scheduled probe (non-reprobe caller) 6 min after the last live success is
  // still inside the 15-min TTL and must be served from cache (behaviour for other callers unchanged).
  clock += 6 * 60_000;
  await providerLimits.fetchAndPersistProviderLimits(id, "scheduled");
  const liveAfterDefaultInTtl = liveCalls;
  await snap("after step4 default +16m (in TTL)");

  // Step 5: a DEFAULT scheduled probe after the 15-min TTL has elapsed must go live again.
  clock += 10 * 60_000;
  await providerLimits.fetchAndPersistProviderLimits(id, "scheduled");
  const liveAfterFifteenPlus = liveCalls;
  await snap("after step5 default +26m (TTL expired)");
  const liveAfterRelease = liveCalls;
  const row = await providersDb.getProviderConnectionById(id);
  const db = core.getDbInstance();
  const resetRows = db.prepare("SELECT window_key AS w, previous_remaining_percentage AS p, new_remaining_percentage AS n, observed_at AS o FROM provider_quota_reset_events WHERE connection_id = ?").all(id);
  console.log(JSON.stringify({ callsAfterFirst, liveAfterFiveMin, liveAfterTenMin, liveAfterFifteenPlus,
    rateLimitedUntil: row?.rateLimitedUntil ?? null, testStatus: row?.testStatus ?? null,
    liveAfterRelease, resetRows, dbTestStatus: row?.testStatus ?? null,
    releasedRateLimitedUntil: row?.rateLimitedUntil ?? null }));

  (globalThis as { Date: unknown }).Date = RealDate;
  globalThis.fetch = originalFetch;
  assert.ok(liveAfterFiveMin > callsAfterFirst, "reprobe at +5 min must make a live call (bypass)");
  assert.ok(liveAfterTenMin > liveAfterFiveMin, "reprobe at +10 min must make a live call (bypass)");
  assert.equal(liveAfterDefaultInTtl, liveAfterTenMin, "default scheduled probe inside 15-min TTL stays cache-served");
  assert.ok(liveAfterFifteenPlus > liveAfterDefaultInTtl, "default scheduled probe after TTL goes live");
  assert.equal(row?.testStatus, "active", "release gate fired on observed weekly reset");
});
