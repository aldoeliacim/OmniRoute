"use strict";
// Verify the mounted runtime prerender manifest retains the immutable routing
// data but uses private preview material, not the public build-time values.
const assert = require("node:assert/strict");
const fs = require("node:fs");
try {
  const read = (path) => JSON.parse(fs.readFileSync(path, "utf8"));
  const reference = read(process.argv[2]);
  const runtime = read(process.argv[3]);
  const publicPreview = reference.preview;
  const privatePreview = runtime.preview;
  if (!publicPreview || !privatePreview) throw new Error("preview configuration is missing");
  const fields = ["previewModeId", "previewModeSigningKey", "previewModeEncryptionKey"];
  assert.deepEqual(Object.keys(publicPreview).sort(), [...fields].sort());
  assert.deepEqual(Object.keys(privatePreview).sort(), [...fields].sort());
  for (const field of fields) {
    const length = field === "previewModeId" ? 32 : 64;
    if (typeof privatePreview[field] !== "string" ||
        !new RegExp(`^[0-9a-f]{${length}}$`).test(privatePreview[field]) ||
        privatePreview[field] === publicPreview[field]) {
      throw new Error(`invalid or public preview field: ${field}`);
    }
  }
  delete reference.preview;
  delete runtime.preview;
  assert.deepEqual(runtime, reference, "prerender routes differ from immutable release");
} catch (error) {
  // Never print the assertion's diff: it could contain runtime preview material.
  console.error("OmniRoute preflight: invalid private prerender manifest");
  process.exitCode = 1;
}
