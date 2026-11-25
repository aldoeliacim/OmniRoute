import test from "node:test";
import assert from "node:assert/strict";

// Review finding (quota-reprobe candidate 3065d3d1b1). `isClaudeWeeklyQuota429Signal`
// ORs raw substring tests (`weekly`, `seven_day`, `seven day`, `7-day`) against the
// UNMASKED persisted error text, so an identifier that merely contains one of those
// words (`weekly_id=7d`, `seven_day_request_id=...`) was read as the weekly window. The
// id-masking (`ID_KEY_VALUE_RE`) only guards the bare-`7d` token branch, and quoted JSON
// identifier fields (`"request_id":"7d"`) are not masked at all.
//
// Fix contract: an identifier key's value never names a window, whichever branch would
// otherwise match it. Genuine weekly wording (`Weekly limit reached`, `seven_day window
// exhausted`, `limit=7d`) and the native account rate-limit wording stay positive.
// Every fixture is synthetic; no provider response format is inferred from them.

const { isClaudeWeeklyQuota429Signal } =
  await import("../../open-sse/services/usage/claudeQuota.ts");

test("RED-ID-1: weekly_id=7d identifier is NOT a weekly 429 signal", () => {
  assert.equal(isClaudeWeeklyQuota429Signal("rate limit exceeded weekly_id=7d"), false);
});

test("RED-ID-2: weekly-named request id key is NOT a weekly 429 signal", () => {
  assert.equal(isClaudeWeeklyQuota429Signal("rate limit exceeded weekly_request_id=abc123"), false);
});

test("RED-ID-3: request_id whose value contains 'weekly' is NOT a weekly 429 signal", () => {
  assert.equal(isClaudeWeeklyQuota429Signal("rate limit exceeded request_id=weekly-7f3a"), false);
});

test("RED-ID-4: seven_day inside an id key is NOT a weekly 429 signal", () => {
  assert.equal(
    isClaudeWeeklyQuota429Signal("rate limit exceeded seven_day_request_id=abc123"),
    false
  );
});

test("RED-ID-5: 7-day inside an id value is NOT a weekly 429 signal", () => {
  assert.equal(isClaudeWeeklyQuota429Signal("rate limit exceeded trace=req_7-day-abc"), false);
});

test("RED-ID-6: quoted JSON request_id with a 7d value is NOT a weekly 429 signal", () => {
  assert.equal(
    isClaudeWeeklyQuota429Signal(
      '{"error":{"type":"rate_limit_error","request_id":"7d"},"message":"rate limit exceeded"}'
    ),
    false
  );
});

test("RED-ID-7: quoted JSON weekly_id field is NOT a weekly 429 signal", () => {
  assert.equal(isClaudeWeeklyQuota429Signal('{"weekly_id":"7d"}'), false);
});

test("RED-ID-8: quoted JSON trace_id whose value contains 'weekly' is NOT a weekly 429 signal", () => {
  assert.equal(
    isClaudeWeeklyQuota429Signal('{"trace_id":"weekly-abc","message":"rate limit exceeded"}'),
    false
  );
});

test("POSITIVE CONTROL: plain weekly wording still classifies as weekly", () => {
  assert.equal(isClaudeWeeklyQuota429Signal("Weekly limit reached"), true);
  assert.equal(isClaudeWeeklyQuota429Signal("seven_day window exhausted"), true);
  assert.equal(isClaudeWeeklyQuota429Signal("seven day quota exhausted"), true);
  assert.equal(isClaudeWeeklyQuota429Signal("7-day quota exhausted"), true);
});

test("POSITIVE CONTROL: window wording after an identifier pair still classifies", () => {
  assert.equal(isClaudeWeeklyQuota429Signal("rate limit exceeded; limit=7d"), true);
  assert.equal(isClaudeWeeklyQuota429Signal("request_id=x;limit=7d"), true);
  assert.equal(
    isClaudeWeeklyQuota429Signal('{"request_id":"req_1","window":"7d","message":"exceeded"}'),
    true
  );
});

test("POSITIVE CONTROL: native account rate-limit wording still classifies as weekly", () => {
  assert.equal(
    isClaudeWeeklyQuota429Signal(
      "This request would exceed your account's rate limit (explicit quota text)"
    ),
    true
  );
});

test("NEGATIVE CONTROL: per-minute RPM text stays non-weekly", () => {
  assert.equal(isClaudeWeeklyQuota429Signal("rate limit exceeded: 50 requests per minute"), false);
});
