import test from "node:test";
import assert from "node:assert/strict";

test("duplicate module copies recognize genuine indeterminate response without trusting wire metadata", async () => {
  const url = new URL("../../open-sse/utils/codexSafetyInspection.ts", import.meta.url);
  const first = await import(`${url.href}?authority=producer`);
  const second = await import(`${url.href}?authority=consumer`);
  assert.notEqual(first.isCodexInspectionIndeterminate, second.isCodexInspectionIndeterminate);
  const body = new ReadableStream<Uint8Array>({ pull() {} }, { highWaterMark: 0 });
  const outcome = await first.inspectCodexSafetyResponse(new Response(body, { status: 403 }), {
    timeoutMs: 10,
  });
  assert.equal(outcome.kind, "indeterminate");
  assert.equal(second.isCodexInspectionIndeterminate(outcome.response), true);
  const forged = new Response(await outcome.response.text(), {
    status: 403,
    headers: { "x-omniroute-inspection": "indeterminate" },
  });
  assert.equal(second.isCodexInspectionIndeterminate(forged), false);
});
