import test from "node:test";
import assert from "node:assert/strict";
import { createServer } from "node:http";
import { once } from "node:events";
import { inspectCodexSafetyResponse } from "../../open-sse/utils/codexSafetyInspection.ts";

test("native loopback stalled 403 inspection cancels the actual HTTP connection", async () => {
  let closed = false;
  const server = createServer((_request, response) => {
    response.writeHead(403, { "content-type": "application/json" });
    response.write('{"error":');
    response.on("close", () => {
      closed = true;
    });
  });
  server.listen(0, "127.0.0.1");
  await once(server, "listening");
  const address = server.address();
  assert.ok(address && typeof address !== "string");
  try {
    const upstream = await fetch(`http://127.0.0.1:${address.port}/`);
    const result = await inspectCodexSafetyResponse(upstream, { timeoutMs: 100 });
    assert.equal(result.kind, "indeterminate");
    const end = performance.now() + 1000;
    while (!closed && performance.now() < end)
      await new Promise((resolve) => setTimeout(resolve, 10));
    assert.equal(closed, true, "real server observes client socket closure");
  } finally {
    server.closeAllConnections();
    await new Promise<void>((resolve, reject) =>
      server.close((err) => (err ? reject(err) : resolve()))
    );
  }
});
