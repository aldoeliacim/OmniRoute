import assert from "node:assert/strict";
import test from "node:test";
import { MuseCodeExecutor } from "../../open-sse/executors/muse-code.ts";
import { executeWithUpstreamStartTimeout } from "../../open-sse/handlers/chatCore/upstreamTimeouts.ts";

test("observe existing outer deadline around stalled 403 inspection and clean up owned transport", async (t) => {
  const client = new AbortController();
  const oldFetch = globalThis.fetch;
  let calls = 0;
  let transportAbort = false;
  globalThis.fetch = async (_url, init) => {
    calls++;
    return new Response(
      new ReadableStream<Uint8Array>({
        start(c) {
          c.enqueue(
            new TextEncoder().encode(
              '{"error":{"code":"","type":"permission_error","message":"Muse Code subscriptions cover requests from the Muse Code client only."}}'
            )
          );
          init!.signal!.addEventListener(
            "abort",
            () => {
              transportAbort = true;
              c.error(init!.signal!.reason);
            },
            { once: true }
          );
          // Deliberately never EOF: this is a stalled HTTP body, not stalled headers.
        },
      }),
      { status: 403 }
    );
  };
  try {
    const executor = new MuseCodeExecutor();
    const start = Date.now();
    let outcome: Record<string, unknown>;
    try {
      const result = await executeWithUpstreamStartTimeout({
        executor,
        provider: "muse-code",
        model: "muse-spark-1.3-contributor",
        connectionTimeoutMs: 30,
        signal: client.signal,
        execute: (signal) =>
          executor.execute({
            model: "muse-spark-1.3-contributor",
            body: { input: "synthetic deadline custody request" },
            stream: false,
            credentials: { apiKey: "synthetic-deadline-key" },
            signal,
          }),
      });
      outcome = { kind: "returned-headers", status: result.response.status };
    } catch (error) {
      assert.equal((error as Error).name, "TimeoutError");
      outcome = { kind: "outer-start-timeout", errorName: (error as Error).name };
    }
    const elapsedMs = Date.now() - start;
    const abortBeforeCleanup = transportAbort;
    client.abort(new DOMException("review-owned cleanup", "AbortError"));
    await new Promise((resolve) => setImmediate(resolve));
    t.diagnostic(
      JSON.stringify({ ...outcome, elapsedMs, calls, abortBeforeCleanup, transportAbort })
    );
    assert.equal(calls, 1);
    assert.equal(transportAbort, true);
  } finally {
    globalThis.fetch = oldFetch;
  }
});
