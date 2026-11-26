import test from "node:test";
import assert from "node:assert/strict";
import {
  inspectCodexSafetyResponse,
  isCodexInspectionIndeterminate,
} from "../../open-sse/utils/codexSafetyInspection.ts";

test("concurrent stalled inspections are bounded, refused without pull, and release admission", async () => {
  let pulls = 0;
  let cancels = 0;
  const sources = Array.from(
    { length: 100 },
    () =>
      new ReadableStream<Uint8Array>(
        {
          pull() {
            pulls++;
          },
          cancel() {
            cancels++;
            return new Promise<void>(() => {});
          },
        },
        { highWaterMark: 0 }
      )
  );
  const pending = sources.map((body) =>
    inspectCodexSafetyResponse(new Response(body, { status: 403 }), { timeoutMs: 100 })
  );
  const results = await Promise.all(pending);
  assert.ok(pulls <= 16, `active reads must be bounded: ${pulls}`);
  assert.equal(cancels, 100);
  assert.ok(
    results.every((r) => r.kind === "indeterminate" && isCodexInspectionIndeterminate(r.response))
  );
  assert.ok(sources.every((body) => !body.locked));
  const next = await inspectCodexSafetyResponse(
    new Response('{"error":{"code":"forbidden"}}', { status: 403 }),
    { timeoutMs: 100 }
  );
  assert.equal(next.kind, "indeterminate", "unconfirmed cancellation retains its admission slot");
});
