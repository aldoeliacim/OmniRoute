import assert from "node:assert/strict";
import test from "node:test";
import { MuseCodeExecutor } from "../../open-sse/executors/muse-code.ts";
import { createChatPipelineHarness } from "./_chatPipelineHarness.ts";

const harness = await createChatPipelineHarness("muse-entitlement-stalled-body");
const db = await import("../../src/lib/db/providers.ts");
const originalRefresh = MuseCodeExecutor.prototype.refreshCredentials;
test.after(() => harness.cleanup());

test("held streaming 403 settles without refresh and cancels its upstream producer", async () => {
  await harness.resetStorage();
  const connection = await db.createProviderConnection({
    provider: "muse-code", authType: "oauth", name: "synthetic-stalled",
    accessToken: "synthetic-stalled-key", expiresAt: new Date(Date.now() + 86400000).toISOString(),
    isActive: true, testStatus: "active",
  });
  let refreshes = 0;
  let dispatches = 0;
  let cancelled = false;
  let source: ReadableStreamDefaultController<Uint8Array> | undefined;
  let enteredPull: () => void = () => {};
  const pulled = new Promise<void>((resolve) => { enteredPull = resolve; });
  MuseCodeExecutor.prototype.refreshCredentials = async () => {
    refreshes++;
    return { accessToken: "synthetic-refreshed-key" };
  };
  globalThis.fetch = async () => {
    dispatches++;
    return new Response(new ReadableStream<Uint8Array>({
      start(controller) { source = controller; },
      pull() { enteredPull(); },
      cancel() { cancelled = true; },
    }, { highWaterMark: 0 }), { status: 403, headers: { "content-type": "application/json" } });
  };
  const request = harness.buildRequest({
    url: "http://localhost/v1/responses",
    headers: { "x-omniroute-connection": String(connection.id) },
    body: { model: "muse-code/muse-spark-1.3-contributor", input: "held synthetic error body", stream: true },
  });
  const pending = harness.handleChat(request);
  let timedOut = false;
  try {
    await pulled;
    const result = await Promise.race([
      pending.then((response) => ({ response })),
      new Promise<null>((resolve) => setTimeout(() => resolve(null), 1000)),
    ]);
    timedOut = result === null;
    assert.ok(result, "held body must settle under a finite owned deadline");
    assert.equal(refreshes, 0);
    assert.equal(dispatches, 1);
    assert.equal(cancelled, true, "source producer must receive cancellation");
  } finally {
    MuseCodeExecutor.prototype.refreshCredentials = originalRefresh;
    if (timedOut) {
      source?.enqueue(new TextEncoder().encode(JSON.stringify({ error: {
        code: "client_attestation_denied", type: "permission_error", message: "Client attestation denied",
      } })));
      source?.close();
      await pending;
    }
  }
});

test("client abort during held streaming 403 retires the producer without refresh", async () => {
  await harness.resetStorage();
  const connection = await db.createProviderConnection({
    provider: "muse-code", authType: "oauth", name: "synthetic-cancel",
    accessToken: "synthetic-cancel-key", expiresAt: new Date(Date.now() + 86400000).toISOString(),
    isActive: true, testStatus: "active",
  });
  let refreshes = 0;
  let dispatches = 0;
  let cancelled = false;
  let source: ReadableStreamDefaultController<Uint8Array> | undefined;
  let enteredPull: () => void = () => {};
  const pulled = new Promise<void>((resolve) => { enteredPull = resolve; });
  MuseCodeExecutor.prototype.refreshCredentials = async () => {
    refreshes++;
    return { accessToken: "synthetic-refreshed-key" };
  };
  globalThis.fetch = async () => {
    dispatches++;
    return new Response(new ReadableStream<Uint8Array>({
      start(controller) { source = controller; },
      pull() { enteredPull(); },
      cancel() { cancelled = true; },
    }, { highWaterMark: 0 }), { status: 403, headers: { "content-type": "application/json" } });
  };
  const controller = new AbortController();
  const original = harness.buildRequest({
    url: "http://localhost/v1/responses",
    headers: { "x-omniroute-connection": String(connection.id) },
    body: { model: "muse-code/muse-spark-1.3-contributor", input: "held cancellation body", stream: true },
  });
  const pending = harness.handleChat(new Request(original, { signal: controller.signal }));
  let timedOut = false;
  try {
    await pulled;
    controller.abort();
    const result = await Promise.race([
      pending.then(() => true, () => true),
      new Promise<false>((resolve) => setTimeout(() => resolve(false), 1000)),
    ]);
    timedOut = !result;
    assert.ok(result, "aborted body read must settle promptly");
    assert.equal(refreshes, 0);
    assert.equal(dispatches, 1);
    assert.equal(cancelled, true, "source producer must receive cancellation");
  } finally {
    MuseCodeExecutor.prototype.refreshCredentials = originalRefresh;
    if (timedOut) {
      source?.enqueue(new TextEncoder().encode(JSON.stringify({ error: {
        code: "client_attestation_denied", type: "permission_error", message: "Client attestation denied",
      } })));
      source?.close();
      await pending.catch(() => {});
    }
  }
});
