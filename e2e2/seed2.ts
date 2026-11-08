// Seed a synthetic DATA_DIR for the compression e2e: one OpenAI-compatible node pointing at
// the capturing fake upstream, one connection, and production's compression settings
// (key_value namespace "compression", copied read-only; no credentials in it).
// Usage (DATA_DIR set): node --import tsx seed2.ts <upstream-url> <prod-compression-settings.json>
import fs from "node:fs";

const upstream = process.argv[2];
const settings = JSON.parse(fs.readFileSync(process.argv[3], "utf8")) as Record<string, string>;
const nodesDb = await import("../src/lib/db/providers.ts");
const core = await import("../src/lib/db/core.ts");

const NODE_ID = "openai-compatible-chat-7e57a11e-0000-4000-8000-000000000002";
await nodesDb.createProviderNode({
  id: NODE_ID,
  type: "openai-compatible",
  name: "Capture Upstream",
  prefix: "capture",
  apiType: "chat",
  baseUrl: `${upstream}/v1`,
});
await nodesDb.createProviderConnection({
  provider: NODE_ID,
  authType: "apikey",
  apiKey: "synthetic-not-a-key",
  name: "capture-connection",
  isActive: true,
  testStatus: "active",
  priority: 1,
  providerSpecificData: { prefix: "capture", baseUrl: `${upstream}/v1` },
});
const db = core.getDbInstance();
const put = db.prepare("INSERT OR REPLACE INTO key_value (namespace, key, value) VALUES (?, ?, ?)");
for (const [key, value] of Object.entries(settings)) put.run("compression", key, value);
core.resetDbInstance();
console.log("seeded", Object.keys(settings).length, "compression keys");
