"use strict";
// Fail closed if the public build key would be used for live Server Actions.
const fs = require("node:fs");
try {
  const encoded = process.env.NEXT_SERVER_ACTIONS_ENCRYPTION_KEY;
  if (typeof encoded !== "string" || !/^[A-Za-z0-9+/]{43}=$/.test(encoded)) {
    throw new Error("missing or malformed runtime Server Actions key");
  }
  const bytes = Buffer.from(encoded, "base64");
  if (bytes.length !== 32 || bytes.toString("base64") !== encoded) {
    throw new Error("runtime Server Actions key must be 32 bytes in canonical base64");
  }
  const manifest = JSON.parse(fs.readFileSync(process.argv[2], "utf8"));
  if (typeof manifest.encryptionKey !== "string" || manifest.encryptionKey.length === 0) {
    throw new Error("Server Actions build manifest is missing its key");
  }
  if (manifest.encryptionKey === encoded) {
    throw new Error("runtime Server Actions key must differ from the public build key");
  }
} catch (error) {
  console.error(`OmniRoute preflight: ${error.message}`);
  process.exitCode = 1;
}
