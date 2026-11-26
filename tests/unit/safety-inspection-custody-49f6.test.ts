import test from "node:test";
import assert from "node:assert/strict";
import {
  inspectCodexSafetyResponse,
  isCodexInspectionIndeterminate,
} from "../../open-sse/utils/codexSafetyInspection.ts";

const code = "misalignment_policy_violation";
test("complete safety and ordinary 403 preserve original bytes", async () => {
  for (const [body, expected] of [
    [JSON.stringify({ error: { code } }), "safety"],
    [JSON.stringify({ error: { code: "forbidden" } }), "ordinary"],
  ] as const) {
    const result = await inspectCodexSafetyResponse(new Response(body, { status: 403 }));
    assert.equal(result.kind, expected);
    if (result.kind !== "indeterminate") assert.equal(await result.response.text(), body);
  }
});
test("declared over-cap fails closed without pulling original", async () => {
  let pulls = 0;
  const stream = new ReadableStream<Uint8Array>(
    {
      pull() {
        pulls++;
      },
    },
    { highWaterMark: 0 }
  );
  const result = await inspectCodexSafetyResponse(
    new Response(stream, { status: 403, headers: { "content-length": "999999" } })
  );
  assert.equal(result.kind, "indeterminate");
  assert.equal(pulls, 0);
});
test("foreign identical body cannot forge the inspection authority", () => {
  const response = new Response(
    JSON.stringify({ error: { message: "Upstream error could not be inspected" } }),
    { status: 403, headers: { "x-omniroute-inspection": "indeterminate" } }
  );
  assert.equal(isCodexInspectionIndeterminate(response), false);
});

test("already aborted inspection cancels without pulling", async () => {
  let cancelled = false;
  const ac = new AbortController();
  ac.abort(new Error("synthetic abort"));
  const body = new ReadableStream<Uint8Array>(
    {
      cancel() {
        cancelled = true;
      },
    },
    { highWaterMark: 0 }
  );
  await assert.rejects(
    inspectCodexSafetyResponse(new Response(body, { status: 403 }), { signal: ac.signal }),
    ac.signal.reason
  );
  assert.equal(cancelled, true);
});

test("a provider uncooperative cancellation does not block deadline", async () => {
  let cancelCalls = 0;
  const body = new ReadableStream<Uint8Array>(
    {
      pull() {},
      cancel() {
        cancelCalls++;
        return new Promise<void>(() => {});
      },
    },
    { highWaterMark: 0 }
  );
  const result = await inspectCodexSafetyResponse(new Response(body, { status: 403 }), {
    timeoutMs: 20,
  });
  assert.equal(result.kind, "indeterminate");
  assert.equal(cancelCalls, 1);
  assert.equal(body.locked, false);
});

test("stalled response times out and cancels owned reader", async () => {
  let cancelled = false;
  const stream = new ReadableStream<Uint8Array>(
    {
      pull() {},
      cancel() {
        cancelled = true;
      },
    },
    { highWaterMark: 0 }
  );
  const result = await inspectCodexSafetyResponse(new Response(stream, { status: 403 }), {
    timeoutMs: 20,
  });
  assert.equal(result.kind, "indeterminate");
  assert.equal(cancelled, true);
});
