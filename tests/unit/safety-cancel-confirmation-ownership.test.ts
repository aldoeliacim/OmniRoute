import test from "node:test";
import assert from "node:assert/strict";
import { inspectCodexSafetyResponse } from "../../open-sse/utils/codexSafetyInspection.ts";

test("fulfilled stream cancellation does not confirm an outstanding source pull has ended", async () => {
  let pulls = 0;
  let cancels = 0;
  const pendingPulls: Array<() => void> = [];
  const make = () =>
    new ReadableStream<Uint8Array>(
      {
        pull() {
          pulls++;
          return new Promise<void>((resolve) => pendingPulls.push(resolve));
        },
        cancel() {
          cancels++;
        },
      },
      { highWaterMark: 0 }
    );
  const first = await Promise.all(
    Array.from({ length: 16 }, () =>
      inspectCodexSafetyResponse(new Response(make(), { status: 403 }), { timeoutMs: 20 })
    )
  );
  assert.ok(first.every((result) => result.kind === "indeterminate"));
  assert.equal(pulls, 16);
  assert.equal(cancels, 16);
  await new Promise((resolve) => setImmediate(resolve));
  const next = await inspectCodexSafetyResponse(new Response(make(), { status: 403 }), {
    timeoutMs: 20,
  });
  assert.equal(next.kind, "indeterminate");
  assert.equal(pulls, 16, "fulfillment of cancel alone must not release an unresolved pull owner");
  for (const resolve of pendingPulls) resolve();
});
