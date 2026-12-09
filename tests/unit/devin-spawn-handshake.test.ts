import assert from "node:assert/strict";
import fs from "node:fs";
import os from "node:os";
import path from "node:path";
import test from "node:test";

const dir = fs.mkdtempSync(path.join(os.tmpdir(), "devin-spawn-handshake-"));
process.env.DATA_DIR = dir;
process.env.CLI_DEVIN_BIN = path.join(dir, "missing-devin");
const { DevinCliExecutor } = await import("../../open-sse/executors/devin-cli.ts");

const execute = (signal?: AbortSignal) => new DevinCliExecutor().execute({
  model: "swe-1-7", body: { messages: [{ role: "user", content: "synthetic" }] },
  stream: true, credentials: {}, signal, log: null,
});

test("missing executable fails before a streaming success response exists", async () => {
  const { response } = await execute();
  assert.equal(response.status, 503);
});

test("an already aborted request never spawns a local executable", async () => {
  const controller = new AbortController();
  controller.abort();
  await assert.rejects(execute(controller.signal), { name: "AbortError" });
});

test.after(() => fs.rmSync(dir, { recursive: true, force: true }));
