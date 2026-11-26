import test from "node:test";
import assert from "node:assert/strict";
import * as refresh from "../../open-sse/handlers/chatCore/skipCredentialRefresh.ts";

test("Codex credential decision hands exact admitted bytes and headers to caller", async () => {
  const bytes = Uint8Array.from([0, 255, 10, 13, 123, 125]);
  const original = new Response(bytes, {
    status: 403,
    statusText: "Forbidden",
    headers: { "x-synthetic": "ok" },
  });
  const inspect = (refresh as Record<string, unknown>).inspectCredentialRefresh as (
    provider: string,
    response: Response
  ) => Promise<{ decision: string; response: Response }>;
  assert.equal(typeof inspect, "function", "ownership-aware contract is installed");
  const result = await inspect("codex", original);
  assert.equal(result.decision, "refresh");
  assert.equal(original.bodyUsed, true);
  assert.notEqual(result.response, original);
  assert.equal(result.response.status, 403);
  assert.equal(result.response.statusText, "Forbidden");
  assert.equal(result.response.headers.get("x-synthetic"), "ok");
  assert.deepEqual(new Uint8Array(await result.response.arrayBuffer()), bytes);
});

test("stalled Codex credential inspection cancels once and returns indeterminate", async () => {
  let cancels = 0;
  const body = new ReadableStream<Uint8Array>(
    {
      cancel() {
        cancels++;
        return new Promise<void>(() => {});
      },
    },
    { highWaterMark: 0 }
  );
  const inspect = (refresh as Record<string, unknown>).inspectCredentialRefresh as (
    provider: string,
    response: Response,
    options: { timeoutMs: number }
  ) => Promise<{ decision: string; response: Response }>;
  assert.equal(typeof inspect, "function");
  const result = await inspect("codex", new Response(body, { status: 403 }), { timeoutMs: 20 });
  assert.equal(result.decision, "indeterminate");
  assert.equal(cancels, 1);
  assert.equal(body.locked, false);
});
