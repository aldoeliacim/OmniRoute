import test from "node:test";
import assert from "node:assert/strict";
import {
  shouldSkipCredentialRefresh,
  inspectCredentialRefresh,
} from "../../open-sse/handlers/chatCore/skipCredentialRefresh.ts";

test("legacy Codex boolean fails closed without acquiring a stalled body", async () => {
  let pulls = 0;
  let controller: ReadableStreamDefaultController<Uint8Array> | undefined;
  const stream = new ReadableStream<Uint8Array>(
    {
      start(c) {
        controller = c;
      },
      pull() {
        pulls++;
      },
    },
    { highWaterMark: 0 }
  );
  const response = new Response(stream, { status: 403 });
  let timer: ReturnType<typeof setTimeout> | undefined;
  const pending = shouldSkipCredentialRefresh("codex", response);
  try {
    const timeout = new Promise<"timeout">((resolve) => {
      timer = setTimeout(() => resolve("timeout"), 5300);
    });
    assert.equal(await Promise.race([pending, timeout]), true);
    assert.equal(pulls, 0);
    assert.equal(response.bodyUsed, false);
    assert.equal(response.body?.locked, false);
  } finally {
    clearTimeout(timer);
    controller?.close();
    await pending;
  }
});

test("ownership-aware Codex ordinary 403 is recoverable and readable", async () => {
  const bytes = '{"error":{"code":"m365_model_not_licensed"}}';
  const original = new Response(bytes, { status: 403 });
  const result = await inspectCredentialRefresh("codex", original);
  assert.equal(result.decision, "refresh");
  assert.equal(await result.response.text(), bytes);
  assert.equal(original.bodyUsed, true);
});
