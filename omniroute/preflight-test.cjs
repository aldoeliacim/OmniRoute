"use strict";
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const { spawnSync } = require("node:child_process");
const check = process.argv[2];
const dir = process.argv[3];
const manifest = path.join(dir, "manifest.json");
const keyA = Buffer.alloc(32, 1).toString("base64");
const keyB = Buffer.alloc(32, 2).toString("base64");
fs.writeFileSync(manifest, JSON.stringify({ encryptionKey: keyA }), { flag: "wx", mode: 0o600 });
function status(value, input = manifest) {
  const env = { PATH: process.env.PATH };
  if (value !== undefined) env.NEXT_SERVER_ACTIONS_ENCRYPTION_KEY = value;
  return spawnSync(process.execPath, [check, input], { env, encoding: "utf8" }).status;
}
assert.notEqual(status(undefined), 0, "absent key must be rejected");
assert.notEqual(status("invalid"), 0, "malformed key must be rejected");
assert.notEqual(status(keyA), 0, "public build key must be rejected");
assert.notEqual(status(keyB, path.join(dir, "missing.json")), 0, "missing manifest must be rejected");
assert.equal(status(keyB), 0, "distinct valid key must pass");
console.log("next_action_key_preflight_negative_and_positive=pass");
