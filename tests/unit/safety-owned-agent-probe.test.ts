import test from "node:test";
import assert from "node:assert/strict";
import { createServer } from "node:http";
import { once } from "node:events";
import { Agent, fetch } from "undici";

test("isolated undici agents close 33 stalled sockets without closing another agent", async () => {
  let requests = 0;
  let closed = 0;
  const server = createServer((request, response) => {
    requests++;
    if (request.url === "/control") {
      response.end("control");
      return;
    }
    response.on("close", () => {
      closed++;
    });
    response.writeHead(403);
    response.write("stalled");
  });
  server.listen(0, "127.0.0.1");
  await once(server, "listening");
  const address = server.address();
  assert.ok(address && typeof address !== "string");
  const url = `http://127.0.0.1:${address.port}`;
  const shared = new Agent({ connections: 1, allowH2: false });
  try {
    assert.equal(await (await fetch(`${url}/control`, { dispatcher: shared })).text(), "control");
    for (let i = 0; i < 33; i++) {
      const owned = new Agent({ connections: 1, pipelining: 0, allowH2: false });
      const response = await fetch(`${url}/stalled`, { dispatcher: owned });
      const reader = response.body!.getReader();
      assert.equal((await reader.read()).done, false);
      await owned.destroy();
      try {
        await reader.read();
      } catch {
        /* expected destroyed request */
      }
      reader.releaseLock();
      const deadline = performance.now() + 1000;
      while (closed < i + 1 && performance.now() < deadline)
        await new Promise((resolve) => setTimeout(resolve, 1));
      assert.equal(closed, i + 1);
    }
    assert.equal(await (await fetch(`${url}/control`, { dispatcher: shared })).text(), "control");
    assert.equal(requests, 35);
  } finally {
    await shared.destroy();
    server.closeAllConnections();
    await new Promise<void>((resolve, reject) =>
      server.close((error) => (error ? reject(error) : resolve()))
    );
  }
});
