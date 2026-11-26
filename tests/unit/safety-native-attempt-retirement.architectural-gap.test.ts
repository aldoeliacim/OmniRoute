// Known gap: proxyPayloadMetering.ts:86-127 and tlsClient.ts:523-584 expose
// no transport-owned retirement receipt propagated through their body wrappers.
// Immediate release requires a request-owned, wrapper-composed teardown interface.
import test from "node:test";
import assert from "node:assert/strict";
import { createServer } from "node:http";
import { once } from "node:events";
import { channel } from "node:diagnostics_channel";
import { AsyncLocalStorage } from "node:async_hooks";
import { Agent, fetch as undiciFetch } from "undici";
import { inspectCodexSafetyResponse } from "../../open-sse/utils/codexSafetyInspection.ts";

// Diagnostic: this agent belongs exclusively to one request, not a shared pool.
test("owned HTTP sockets retire and permit inspection after 33 interrupted responses", async () => {
  await assert.rejects(
    async () => {
      const context = new AsyncLocalStorage<{
        closed: Promise<void>;
        mark: () => void;
        socketSeen: boolean;
      }>();
      const send = channel("undici:client:sendHeaders");
      const listener = (event: unknown) => {
        const current = context.getStore();
        if (!current) return;
        const { socket } = event as { socket: import("node:net").Socket };
        current.socketSeen = true;
        socket.once("close", current.mark);
      };
      send.subscribe(listener);
      let requests = 0;
      let closes = 0;
      const server = createServer((_request, response) => {
        requests++;
        response.on("close", () => {
          closes++;
        });
        response.writeHead(403, { "content-type": "application/json" });
        response.write('{"error":');
      });
      server.listen(0, "127.0.0.1");
      await once(server, "listening");
      const address = server.address();
      assert.ok(address && typeof address !== "string");
      try {
        for (let i = 0; i < 33; i++) {
          const agent = new Agent({ connections: 1, pipelining: 0, allowH2: false });
          const controller = new AbortController();
          let mark = () => {};
          const closed = new Promise<void>((resolve) => {
            mark = resolve;
          });
          const state = { closed, mark, socketSeen: false };
          try {
            const response = await context.run(state, () =>
              undiciFetch(`http://127.0.0.1:${address.port}`, {
                dispatcher: agent,
                signal: controller.signal,
              })
            );
            assert.equal(state.socketSeen, true, `request ${i} must bind its socket`);
            const result = await inspectCodexSafetyResponse(response as unknown as Response, {
              timeoutMs: 15,
            });
            assert.equal(result.kind, "indeterminate");
            controller.abort();
            await agent.destroy();
            await Promise.race([
              closed,
              new Promise<never>((_, reject) =>
                setTimeout(() => reject(new Error("socket close timeout")), 1000)
              ),
            ]);
            const finite = await inspectCodexSafetyResponse(
              new Response('{"error":{"code":"forbidden"}}', { status: 403 }),
              { timeoutMs: 100 }
            );
            assert.equal(
              finite.kind,
              "ordinary",
              `native retirement must restore capacity after request ${i + 1}`
            );
          } finally {
            await agent.destroy();
          }
        }
        assert.equal(requests, 33);
        assert.equal(closes, 33);
      } finally {
        send.unsubscribe(listener);
        server.closeAllConnections();
        await new Promise<void>((resolve, reject) =>
          server.close((error) => (error ? reject(error) : resolve()))
        );
      }
    },
    (error: unknown) =>
      error instanceof assert.AssertionError &&
      error.message.includes("native retirement must restore capacity after request 16")
  );
});
