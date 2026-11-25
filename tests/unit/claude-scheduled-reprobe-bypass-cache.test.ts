import { describe, it, beforeEach, afterEach } from "node:test";
import { strict as assert } from "node:assert";
import {
  CLAUDE_USAGE_SUCCESS_TTL_MS,
  _resetClaudeUsagePollingState,
  getClaudeUsage,
} from "../../open-sse/services/usage/claude.ts";
import { _resetClaudeOauthUsageCooldown } from "../../open-sse/services/claudeUsageCooldown.ts";

// Bug 1 (latency). The scheduled Claude weekly re-probe is meant to detect an early weekly reset
// within ~5 min. But `getClaudeUsage` served a cached success for the full CLAUDE_USAGE_SUCCESS_TTL_MS
// (15 min) when `forceRefresh` was false, which is what the scheduled path sent. So the re-probe made
// no live call for up to 15 min.
//
// Contract under test: the scheduled reprobe path must reach the live endpoint at +5 min, while the
// default (manual/other) callers keep their existing cache behaviour.

const OAUTH_URL = "https://api.anthropic.com/api/oauth/usage";
const body = {
  five_hour: { utilization: 42, resets_at: "2099-01-01T05:00:00Z" },
  seven_day: { utilization: 10, resets_at: "2099-01-07T00:00:00Z" },
};
const FIVE_MIN_MS = 5 * 60_000;
const originalFetch = globalThis.fetch;
const originalNow = Date.now;
let clock = Date.parse("2026-11-25T12:00:00.000Z");
let liveCalls = 0;

beforeEach(() => {
  _resetClaudeUsagePollingState();
  _resetClaudeOauthUsageCooldown();
  liveCalls = 0;
  Date.now = () => clock;
  globalThis.fetch = (async (input: RequestInfo | URL) => {
    if (String(input) === OAUTH_URL) {
      liveCalls += 1;
      return new Response(JSON.stringify(body), {
        status: 200,
        headers: { "content-type": "application/json" },
      });
    }
    return new Response(null, { status: 404 });
  }) as typeof fetch;
});

afterEach(() => {
  Date.now = originalNow;
  globalThis.fetch = originalFetch;
  _resetClaudeUsagePollingState();
  _resetClaudeOauthUsageCooldown();
});

describe("Claude scheduled weekly re-probe bypasses the 15-min success cache (bug 1)", () => {
  it("RED-1: a scheduled re-probe at +5 min makes a live call (not served from cache)", async () => {
    // First probe: a live success is cached.
    await getClaudeUsage("synthetic-token-sched", { forceRefresh: false });
    assert.equal(liveCalls, 1);

    // The scheduler re-probes ~5 min later. The scheduled path must bypass the success cache.
    clock += FIVE_MIN_MS;
    await getClaudeUsage("synthetic-token-sched", { bypassSuccessCache: true });
    assert.equal(liveCalls, 2, "scheduled re-probe at +5 min must reach the live endpoint");
  });

  it("POSITIVE CONTROL: a non-bypass (default) probe at +5 min is still served from cache", async () => {
    await getClaudeUsage("synthetic-token-default", { forceRefresh: false });
    clock += FIVE_MIN_MS;
    await getClaudeUsage("synthetic-token-default", { forceRefresh: false });
    assert.equal(liveCalls, 1, "default probes keep the 15-min success cache");
  });

  it("POSITIVE CONTROL: the 15-min TTL still holds for the default path", async () => {
    await getClaudeUsage("synthetic-token-ttl", { forceRefresh: false });
    clock += CLAUDE_USAGE_SUCCESS_TTL_MS - 1;
    await getClaudeUsage("synthetic-token-ttl", { forceRefresh: false });
    assert.equal(liveCalls, 1, "still inside the default TTL");
    clock += 2;
    await getClaudeUsage("synthetic-token-ttl", { forceRefresh: false });
    assert.equal(liveCalls, 2, "live once the default TTL has passed");
  });
});
