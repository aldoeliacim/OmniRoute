import assert from "node:assert/strict";
import fs from "node:fs";
import os from "node:os";
import path from "node:path";
import test from "node:test";

const dir = fs.mkdtempSync(path.join(os.tmpdir(), "devin-combo-origin-"));
process.env.DATA_DIR = dir;
process.env.DISABLE_SQLITE_AUTO_BACKUP = "true";
process.env.CLI_DEVIN_BIN = path.join(dir, "not-installed");
const { handleComboChat } = await import("../../open-sse/services/combo.ts");
const { handleChatCore } = await import("../../open-sse/handlers/chatCore.ts");
const { resetDbInstance } = await import("../../src/lib/db/core.ts");
const { waitForCallLogSaves } = await import("../../src/lib/usage/callLogs.ts");
const log = { info: () => {}, warn: () => {}, error: () => {}, debug: () => {} };

for (const stream of [false, true]) {
  test(`native missing Devin must advance once to healthy alternate (stream=${stream})`, async () => {
    const attempts: string[] = [];
    const body = { stream, messages: [{ role: "user", content: "offline fixture" }] };
    const response = await handleComboChat({
      body,
      combo: {
        name: `devin-native-origin-${stream}`,
        strategy: "priority",
        models: ["devin-cli/swe-1-7", "devin-cli/swe-1-6", "openai/offline-healthy"],
        config: { maxRetries: 0, maxSetRetries: 0, retryDelayMs: 0, fallbackDelayMs: 0 },
      },
      handleSingleModel: async (_body, model) => {
        attempts.push(model);
        if (model.startsWith("devin-cli/")) {
          const result = await handleChatCore({
            body: { ...body, model },
            modelInfo: { provider: "devin-cli", model: model.split("/")[1], extendedContext: false },
            credentials: { connectionId: "fixture-connection", providerSpecificData: {} },
            connectionId: "fixture-connection",
            log,
            clientRawRequest: { endpoint: "/v1/chat/completions", body, headers: new Headers() },
          } as never);
          return result.response;
        }
        return Response.json({ choices: [{ message: { content: "healthy alternate" } }] });
      },
      isModelAvailable: async () => true,
      log,
      settings: {},
      allCombos: null,
    });
    const text = await response.text();
    assert.equal(response.status, 200, `unexpected response: ${text}; attempts: ${attempts}`);
    assert.match(text, /healthy alternate/);
    assert.deepEqual(attempts, ["devin-cli/swe-1-7", "openai/offline-healthy"]);
  });
}

test.after(async () => {
  await waitForCallLogSaves(5000);
  resetDbInstance();
});
