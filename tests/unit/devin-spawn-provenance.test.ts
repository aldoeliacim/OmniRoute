import assert from "node:assert/strict";
import fs from "node:fs";
import os from "node:os";
import path from "node:path";
import test from "node:test";

const dir = fs.mkdtempSync(path.join(os.tmpdir(), "devin-authority-"));
process.env.DATA_DIR = dir;
process.env.CLI_DEVIN_BIN = path.join(dir, "missing");
const { DevinCliExecutor } = await import("../../open-sse/executors/devin-cli.ts");
const provenance = await import("../../open-sse/utils/localDevinSpawnFailure.ts");
const duplicate = await import("../../open-sse/utils/localDevinSpawnFailure.ts?duplicate");
const duplicateExecutor = await import("../../open-sse/executors/devin-cli.ts?duplicate-executor");
const { withSelectedConnectionHeader } = await import("../../src/sse/handlers/chat/selectedConnectionHeader.ts");
const execute = () => new DevinCliExecutor().execute({
  model: "swe-1-7", body: { messages: [{ role: "user", content: "offline" }] },
  stream: true, credentials: {}, signal: undefined, log: null,
});

test("only genuine spawn failures transfer authority across actual wrappers, nested clones and duplicate graph", async () => {
  const { response } = await execute();
  assert.equal(provenance.isLocalDevinSpawnFailure(response), true);
  assert.equal(duplicate.isLocalDevinSpawnFailure(response), true);
  assert.equal(duplicateExecutor.isLocalDevinSpawnFailure(response), true, "duplicate executor module must recognize producer origin");
  const forged = Response.json({ error: { message: "Devin CLI could not be started", type: "server_error" } }, { status: 503 });
  assert.equal(provenance.isLocalDevinSpawnFailure(forged), false);
  assert.equal(provenance.isLocalDevinSpawnFailure(provenance.inheritLocalDevinSpawnFailure(forged, new Response())), false);
  const borrowedClone = response.clone;
  assert.equal(provenance.isLocalDevinSpawnFailure(borrowedClone.call(forged)), false);
  const immutable = Response.redirect("https://example.invalid", 302);
  provenance.inheritLocalDevinSpawnFailure(response, immutable);
  const wrapped = withSelectedConnectionHeader(immutable, "synthetic");
  assert.notEqual(wrapped, immutable);
  assert.equal(provenance.isLocalDevinSpawnFailure(wrapped.clone().clone()), true);
  assert.equal(provenance.isLocalDevinSpawnFailure(response.clone().clone()), true);
});

test("EACCES is a real spawn failure, and installing an executable recovers", async () => {
  const bin = process.env.CLI_DEVIN_BIN!;
  fs.writeFileSync(bin, "#!/bin/sh\nexit 0\n", { mode: 0o600 });
  const refused = await execute();
  assert.equal(provenance.isLocalDevinSpawnFailure(refused.response), true);
  fs.chmodSync(bin, 0o700);
  const recovered = await execute();
  assert.equal(recovered.response.status, 200);
  assert.equal(provenance.isLocalDevinSpawnFailure(recovered.response), false);
  await recovered.response.text();
});
