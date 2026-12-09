import assert from "node:assert/strict";
import fs from "node:fs";
import os from "node:os";
import path from "node:path";
import test from "node:test";
import { setTimeout as delay } from "node:timers/promises";

const dir = fs.mkdtempSync(path.join(os.tmpdir(), "devin-child-custody-"));
process.env.DATA_DIR = dir;
const bin = path.join(dir, "devin");
const pidFile = path.join(dir, "pid");
fs.writeFileSync(bin, `#!${process.execPath}\nimport { writeFileSync } from 'node:fs'; process.on('SIGTERM', () => {}); writeFileSync(${JSON.stringify(pidFile)}, String(process.pid)); setInterval(() => {}, 1000);\n`, { mode: 0o700 });
process.env.CLI_DEVIN_BIN = bin;
const { DevinCliExecutor } = await import("../../open-sse/executors/devin-cli.ts");

test("cancelling a spawned child eventually reaps a SIGTERM-resistant process", async () => {
  const result = await new DevinCliExecutor().execute({
    model: "swe-1-7", body: { messages: [{ role: "user", content: "offline" }] },
    stream: true, credentials: {}, signal: undefined, log: null,
  });
  for (let i = 0; i < 200 && !fs.existsSync(pidFile); i++) await delay(10);
  assert.ok(fs.existsSync(pidFile), "native child did not reach its ready barrier");
  const pid = Number(fs.readFileSync(pidFile, "utf8"));
  try {
    await result.response.body!.cancel();
    for (let i = 0; i < 200 && fs.existsSync(`/proc/${pid}`); i++) await delay(10);
    assert.equal(fs.existsSync(`/proc/${pid}`), false, "cancel must reap the owned child, not merely send SIGTERM");
  } finally {
    try { process.kill(pid, "SIGKILL"); } catch { /* already reaped */ }
  }
});
