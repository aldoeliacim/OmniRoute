// Seed a synthetic DATA_DIR: one OpenAI-compatible node pointing at the fake upstream,
// one connection, and a two-target priority combo. Run with DATA_DIR set.
const upstream = process.argv[2];
const nodesDb = await import("../src/lib/db/providers.ts");
const combosDb = await import("../src/lib/db/combos.ts");
const core = await import("../src/lib/db/core.ts");

const NODE_ID = "openai-compatible-chat-7e57a11e-0000-4000-8000-000000000001";
await nodesDb.createProviderNode({
  id: NODE_ID,
  type: "openai-compatible",
  name: "Probe Upstream",
  prefix: "probe",
  apiType: "chat",
  baseUrl: `${upstream}/v1`,
});
await nodesDb.createProviderConnection({
  provider: NODE_ID,
  authType: "apikey",
  apiKey: "synthetic-probe-key",
  name: "probe-connection",
  isActive: true,
  testStatus: "active",
  priority: 1,
  providerSpecificData: { prefix: "probe", baseUrl: `${upstream}/v1` },
});
await nodesDb.createProviderConnection({
  provider: NODE_ID,
  authType: "apikey",
  apiKey: "synthetic-probe-key-2",
  name: "probe-connection-2",
  isActive: true,
  testStatus: "active",
  priority: 2,
  providerSpecificData: { prefix: "probe", baseUrl: `${upstream}/v1` },
});
await combosDb.createCombo({
  name: "probe-combo",
  strategy: "priority",
  models: ["probe/safety-stream", "probe/ok-model"],
  config: { maxRetries: 2, maxSetRetries: 1, retryDelayMs: 0, setRetryDelayMs: 0 },
});
core.resetDbInstance();
console.log("seeded");
