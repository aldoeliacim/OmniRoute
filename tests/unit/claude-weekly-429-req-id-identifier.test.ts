import test from "node:test";
import assert from "node:assert/strict";

// Reviewer MEDIUM: `isClaudeWeeklyQuota429Signal` treated `_`, `=`, `-`, `:` and `.` as
// delimiters around a `7d` token, so a bare `7d` inside an identifier such as
// `request_id=req_7d` classified as the WEEKLY window. Every fixture below is synthetic;
// no real provider error format is inferred from them.
//
// Fix contract: a `7d` inside an identifier never counts. `_` joins identifier
// characters, and a `7d` that is the value of an id-like key (`id=`, `request_id=`,
// `trace:`, ...) is an identifier. Genuine window wording (`limit=7d`,
// `weekly limit 7d reached`) stays weekly.

const { isClaudeWeeklyQuota429Signal } = await import(
  "../../open-sse/services/usage/claudeQuota.ts"
);

test("RED-MED-1: req_7d inside request_id is NOT a weekly 429 signal", () => {
  assert.equal(isClaudeWeeklyQuota429Signal("rate limit exceeded; request_id=req_7d"), false);
});

test("RED-MED-2: req_7d9f inside request_id is NOT a weekly 429 signal", () => {
  assert.equal(isClaudeWeeklyQuota429Signal("rate limit exceeded; request_id=req_7d9f"), false);
});

test("RED-MED-3: id=7d is NOT a weekly 429 signal", () => {
  assert.equal(isClaudeWeeklyQuota429Signal("rate limit exceeded id=7d"), false);
});

test("RED-MED-4: req_7d_xyz is NOT a weekly 429 signal", () => {
  assert.equal(isClaudeWeeklyQuota429Signal("rate limit exceeded req_7d_xyz"), false);
});

test("RED-MED-5: a 7d value under an id-like key (request_id=7d) is NOT a weekly 429 signal", () => {
  assert.equal(isClaudeWeeklyQuota429Signal("rate limit exceeded request_id=7d"), false);
  assert.equal(isClaudeWeeklyQuota429Signal("rate limit exceeded trace:7d"), false);
});

test("RED-MED-6: identifier prefixes with dash, colon or dot are NOT weekly", () => {
  assert.equal(isClaudeWeeklyQuota429Signal("rate limit exceeded req-7d"), false);
  assert.equal(isClaudeWeeklyQuota429Signal("rate limit exceeded req:7d"), false);
  assert.equal(isClaudeWeeklyQuota429Signal("rate limit exceeded req.7d"), false);
});

test("RED-MED-7: an identifier and a separate window in the same text still classify", () => {
  assert.equal(isClaudeWeeklyQuota429Signal("request_id=x;limit=7d"), true);
});

test("POSITIVE CONTROL: window wording with a standalone 7d token stays weekly", () => {
  assert.equal(isClaudeWeeklyQuota429Signal("limit=7d"), true);
  assert.equal(isClaudeWeeklyQuota429Signal("weekly limit 7d reached"), true);
  assert.equal(isClaudeWeeklyQuota429Signal("rate limit exceeded for 7d window"), true);
  assert.equal(isClaudeWeeklyQuota429Signal("window:7d exhausted"), true);
});
