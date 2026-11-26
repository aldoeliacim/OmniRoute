import test from "node:test";
import assert from "node:assert/strict";

test("duplicate module instances share bounded admission and retire pulling with hostile cancel", async () => {
  const root = new URL("../../open-sse/utils/codexSafetyInspection.ts", import.meta.url);
  const left = await import(`${root.href}?instance=left`);
  const right = await import(`${root.href}?instance=right`);
  assert.notEqual(left.inspectCodexSafetyResponse, right.inspectCodexSafetyResponse);
  let pulls = 0;
  let cancellations = 0;
  const sources = Array.from(
    { length: 32 },
    () =>
      new ReadableStream<Uint8Array>(
        {
          pull() {
            pulls++;
          },
          cancel() {
            cancellations++;
            return new Promise<void>(() => {});
          },
        },
        { highWaterMark: 0 }
      )
  );
  const pending = sources.map((source, i) =>
    (i % 2 ? left : right).inspectCodexSafetyResponse(new Response(source, { status: 403 }), {
      timeoutMs: 50,
    })
  );
  const outcomes = await Promise.all(pending);
  assert.ok(pulls <= 16, `global admitted pulls: ${pulls}`);
  assert.equal(cancellations, 32);
  assert.ok(sources.every((s) => !s.locked));
  assert.ok(outcomes.every((r) => r.kind === "indeterminate"));
  const previous = pulls;
  await new Promise((resolve) => setTimeout(resolve, 20));
  assert.equal(pulls, previous, "retired readers do not initiate additional pulls");
  const next = await right.inspectCodexSafetyResponse(new Response("ordinary", { status: 403 }), {
    timeoutMs: 100,
  });
  assert.equal(
    next.kind,
    "indeterminate",
    "unconfirmed source retirement remains quarantined across module copies"
  );
});
