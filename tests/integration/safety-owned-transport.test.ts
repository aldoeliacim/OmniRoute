import test, { mock } from "node:test";
import assert from "node:assert/strict";
import { createServer } from "node:http";
import { once } from "node:events";
import dns from "node:dns";

process.env.REQUIRE_API_KEY = "false";
process.env.API_KEY_SECRET = "synthetic-test-only";
process.env.OMNIROUTE_CODEX_WS_ENABLED = "false";
process.env.PROVIDER_SAFETY_STOPS_TERMINAL = "true";
const { initTranslators } = await import("../../open-sse/translator/index.ts");
const db = await import("../../src/lib/db/providers.ts");
const { handleChat } = await import("../../src/sse/handlers/chat.ts");
const { setSafeOutboundPinnedFetchTestOverride } =
  await import("../../src/shared/network/safeOutboundFetch.ts");
initTranslators();
const lookup = mock.method(
  dns.promises,
  "lookup",
  async () => [{ address: "8.8.8.8", family: 4 }] as never
);
setSafeOutboundPinnedFetchTestOverride(
  () => async () => Response.json({ name: "@openai/codex", version: "0.199.0" })
);
const nativeFetch = globalThis.fetch;
test.after(() => {
  globalThis.fetch = nativeFetch;
  lookup.mock.restore();
  setSafeOutboundPinnedFetchTestOverride(undefined);
});

for (const stream of [false, true])
  for (const endpoint of ["responses", "chat/completions"]) {
    test(`actual ${endpoint} ${stream ? "stream" : "json"} aborts its HTTP attempt on indeterminate 403`, async () => {
      let sends = 0;
      let closed = 0;
      let aborted = 0;
      const server = createServer((_request, response) => {
        sends++;
        response.on("close", () => {
          closed++;
        });
        response.writeHead(403, { "content-type": "application/json" });
        response.write('{"error":');
      });
      server.listen(0, "127.0.0.1");
      await once(server, "listening");
      const address = server.address();
      assert.ok(address && typeof address !== "string");
      const a = await db.createProviderConnection({
        provider: "codex",
        name: "native-a",
        authType: "oauth",
        accessToken: "synthetic-a",
        isActive: true,
        priority: 1,
        providerSpecificData: { codexFingerprintMode: "off" },
      });
      const b = await db.createProviderConnection({
        provider: "codex",
        name: "native-b",
        authType: "oauth",
        accessToken: "synthetic-b",
        isActive: true,
        priority: 2,
        providerSpecificData: { codexFingerprintMode: "off" },
      });
      globalThis.fetch = async (input, init) => {
        assert.equal(new URL(String(input)).hostname, "chatgpt.com");
        init?.signal?.addEventListener(
          "abort",
          () => {
            aborted++;
          },
          { once: true }
        );
        return nativeFetch(`http://127.0.0.1:${address.port}/`, init);
      };
      try {
        const body =
          endpoint === "responses"
            ? {
                model: "codex/gpt-5.5",
                stream,
                input: [
                  {
                    type: "message",
                    role: "user",
                    content: [{ type: "input_text", text: "synthetic" }],
                  },
                ],
              }
            : {
                model: "codex/gpt-5.5",
                stream,
                messages: [{ role: "user", content: "synthetic" }],
              };
        const response = await handleChat(
          new Request(`http://localhost/v1/${endpoint}`, {
            method: "POST",
            headers: { "content-type": "application/json" },
            body: JSON.stringify(body),
          })
        );
        await response.text();
        assert.equal(response.status, 403);
        assert.equal(sends, 1);
        assert.equal(
          aborted,
          1,
          "the actual attempt signal must be aborted, not merely its body reader"
        );
        const end = performance.now() + 1000;
        while (!closed && performance.now() < end)
          await new Promise((resolve) => setTimeout(resolve, 10));
        assert.equal(closed, 1);
        assert.equal((await db.getProviderConnectionById(a.id))?.isActive, true);
        assert.equal((await db.getProviderConnectionById(b.id))?.isActive, true);
      } finally {
        await db.updateProviderConnection(a.id, { isActive: false });
        await db.updateProviderConnection(b.id, { isActive: false });
        server.closeAllConnections();
        await new Promise<void>((resolve, reject) =>
          server.close((err) => (err ? reject(err) : resolve()))
        );
      }
    });
  }
