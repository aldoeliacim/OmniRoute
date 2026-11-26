import test from "node:test";
import assert from "node:assert/strict";
import { proxyFetch, runWithProxyContext } from "../../open-sse/utils/proxyFetch.ts";

test("relay carries caller abort past headers into an unsettled response body", async () => {
  const caller = new AbortController();
  let transportSignal: AbortSignal | null | undefined;
  const response = await runWithProxyContext(
    { type: "vercel", host: "relay.invalid", relayAuth: "synthetic" },
    () =>
      proxyFetch(
        "https://upstream.invalid/",
        { signal: caller.signal },
        {
          undiciFetch: async (_url, options) => {
            transportSignal = options?.signal;
            return new Response(new ReadableStream<Uint8Array>({ pull() {} }), { status: 403 });
          },
          recordTraffic: () => {},
        }
      )
  );
  assert.equal(response.status, 403);
  assert.ok(transportSignal);
  caller.abort(new Error("caller stopped"));
  assert.equal(
    transportSignal.aborted,
    true,
    "relay transport must observe body-phase cancellation"
  );
  await response.body?.cancel();
});
