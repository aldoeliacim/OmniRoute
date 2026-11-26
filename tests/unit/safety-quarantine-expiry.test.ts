import test from "node:test";
import assert from "node:assert/strict";
import { inspectCodexSafetyResponse } from "../../open-sse/utils/codexSafetyInspection.ts";

test("unknown interrupted pulls remain bounded during quarantine, then admission expires", async () => {
  let pulls = 0;
  const source = () =>
    new Response(
      new ReadableStream<Uint8Array>(
        {
          pull() {
            pulls++;
            return new Promise<void>(() => {});
          },
          cancel() {
            return new Promise<void>(() => {});
          },
        },
        { highWaterMark: 0 }
      ),
      { status: 403 }
    );
  await Promise.all(
    Array.from({ length: 16 }, () => inspectCodexSafetyResponse(source(), { timeoutMs: 15 }))
  );
  assert.equal(pulls, 16);
  const finite = () => new Response('{"error":{"code":"forbidden"}}', { status: 403 });
  assert.equal((await inspectCodexSafetyResponse(finite())).kind, "indeterminate");
  assert.equal(pulls, 16);
  await new Promise((resolve) => setTimeout(resolve, 1200));
  assert.equal((await inspectCodexSafetyResponse(finite())).kind, "ordinary");
});
