"use strict";
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const { spawnSync } = require("node:child_process");
const [check, dir] = process.argv.slice(2);
const reference = { version: 4, routes: { "/example": { initialRevalidateSeconds: false } },
  preview: { previewModeId: "11".repeat(16), previewModeSigningKey: "22".repeat(32), previewModeEncryptionKey: "33".repeat(32) } };
const privatePreview = { previewModeId: "44".repeat(16), previewModeSigningKey: "55".repeat(32), previewModeEncryptionKey: "66".repeat(32) };
const a = path.join(dir, "public.json");
fs.writeFileSync(a, JSON.stringify(reference), { flag: "wx", mode: 0o600 });
let i = 0;
function status(value) {
  const b = path.join(dir, `candidate-${++i}.json`);
  fs.writeFileSync(b, JSON.stringify(value), { flag: "wx", mode: 0o600 });
  return spawnSync(process.execPath, [check, a, b], { encoding: "utf8" }).status;
}
assert.equal(status({ ...reference, preview: privatePreview }), 0, "private values and identical routes must pass");
assert.notEqual(status(reference), 0, "public values must be rejected");
assert.notEqual(status({ ...reference, preview: { ...privatePreview, previewModeSigningKey: reference.preview.previewModeSigningKey } }), 0, "one public value must be rejected");
assert.notEqual(status({ ...reference, preview: { ...privatePreview, previewModeId: "not-hex" } }), 0, "malformed value must be rejected");
assert.notEqual(status({ ...reference, preview: { ...privatePreview, unexpected: "value" } }), 0, "extra field must be rejected");
assert.notEqual(status({ ...reference, preview: privatePreview, routes: {} }), 0, "changed routes must be rejected");
assert.notEqual(status({ ...reference, preview: undefined }), 0, "missing preview must be rejected");
console.log("next_preview_preflight_negative_and_positive=pass");
