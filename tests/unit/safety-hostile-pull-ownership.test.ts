import test from "node:test";
import assert from "node:assert/strict";
import { inspectCodexSafetyResponse } from "../../open-sse/utils/codexSafetyInspection.ts";

test("unsettled provider pulls retain admission instead of admitting unbounded owners", async () => {
  let pulls = 0;
  let stop: (() => void)[] = [];
  const make = () =>
    new ReadableStream<Uint8Array>(
      {
        pull() {
          pulls++;
          return new Promise<void>((resolve) => {
            stop.push(resolve);
          });
        },
        cancel() {
          return new Promise<void>(() => {});
        },
      },
      { highWaterMark: 0 }
    );
  const first = Array.from({ length: 16 }, () =>
    inspectCodexSafetyResponse(new Response(make(), { status: 403 }), { timeoutMs: 20 })
  );
  await Promise.all(first);
  assert.equal(pulls, 16);
  const second = Array.from({ length: 16 }, () =>
    inspectCodexSafetyResponse(new Response(make(), { status: 403 }), { timeoutMs: 20 })
  );
  await Promise.all(second);
  assert.equal(pulls, 16, "unsettled provider pull owners must continue consuming admission");
  for (const release of stop) release();
  stop = [];
});
