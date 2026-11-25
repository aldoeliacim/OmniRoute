import test from "node:test";
import assert from "node:assert/strict";

// Bug 3 (weak weekly-429 classifier). `isClaudeWeeklyQuota429Signal` used a bare
// `lower.includes("7d")`, so any "7d" substring anywhere in the persisted upstream
// error (a request id, a header fragment, a hex run) was read as a WEEKLY window.
// A per-minute 429 carrying `request_id=req_7d9f` was then misclassified, and the
// weekly re-probe / early-reset release path would act on a non-weekly cooldown.
//
// Fix contract: "7d" counts only as a standalone token (not glued to letters or
// digits on either side). Genuine weekly wording still classifies.

const { isClaudeWeeklyQuota429Signal } = await import(
  "../../open-sse/services/usage/claudeQuota.ts"
);

test("RED-3: a '7d' inside a request id is NOT a weekly 429 signal", () => {
  assert.equal(
    isClaudeWeeklyQuota429Signal("rate limit exceeded; request_id=req_7d9f"),
    false,
    "req_7d9f is a request id, not a weekly window"
  );
});

test("RED-3: '7d' embedded in a hex/alnum run is NOT a weekly 429 signal", () => {
  assert.equal(isClaudeWeeklyQuota429Signal("rate limit exceeded id=ab7d12"), false);
  assert.equal(isClaudeWeeklyQuota429Signal("rate limit exceeded 7dx"), false);
});

test("POSITIVE CONTROL: standalone '7d' window token still classifies as weekly", () => {
  assert.equal(isClaudeWeeklyQuota429Signal("rate limit exceeded for 7d window"), true);
  assert.equal(isClaudeWeeklyQuota429Signal("7d quota exhausted"), true);
  assert.equal(isClaudeWeeklyQuota429Signal("limit=7d"), true);
});

test("POSITIVE CONTROL: explicit weekly wording still classifies as weekly", () => {
  assert.equal(
    isClaudeWeeklyQuota429Signal("This request would exceed your account's weekly rate limit"),
    true
  );
  assert.equal(isClaudeWeeklyQuota429Signal("seven_day window exhausted"), true);
  assert.equal(isClaudeWeeklyQuota429Signal("seven day quota exhausted"), true);
  assert.equal(isClaudeWeeklyQuota429Signal("7-day quota exhausted"), true);
});

test("NEGATIVE CONTROL: per-minute RPM text stays non-weekly", () => {
  assert.equal(
    isClaudeWeeklyQuota429Signal("rate limit exceeded: 50 requests per minute"),
    false
  );
});
