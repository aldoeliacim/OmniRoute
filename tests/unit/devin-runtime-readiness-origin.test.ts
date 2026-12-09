import assert from "node:assert/strict";
import fs from "node:fs";
import os from "node:os";
import path from "node:path";
import test from "node:test";

const dir = fs.mkdtempSync(path.join(os.tmpdir(), "devin-origin-"));
process.env.DATA_DIR = dir;
process.env.CLI_DEVIN_BIN = path.join(dir, "missing-devin");
const { DevinCliExecutor } = await import("../../open-sse/executors/devin-cli.ts");
const { ensureStreamReadiness } = await import("../../open-sse/utils/streamReadiness.ts");

test("a real missing local executable is distinguishable from an untrusted empty stream", async () => {
  const executor = new DevinCliExecutor();
  const { response } = await executor.execute({
    model: "swe-1-7",
    body: { messages: [{ role: "user", content: "synthetic" }] },
    stream: true,
    credentials: {},
    signal: undefined,
    log: null,
  });
  const local = await ensureStreamReadiness(response, { timeoutMs: 3000, provider: "devin-cli" });
  const empty = await ensureStreamReadiness(
    new Response("data: [DONE]\n\n", { headers: { "Content-Type": "text/event-stream" } }),
    { timeoutMs: 3000, provider: "devin-cli" }
  );
  assert.equal(local.ok, false);
  assert.equal(empty.ok, false);
  if (local.ok || empty.ok) return;
  assert.equal(empty.code, "STREAM_EARLY_EOF");
  assert.notEqual(local.code, empty.code, "native missing executable must retain its distinct origin");
});

test.after(() => { fs.rmSync(dir, { recursive: true, force: true }); });
