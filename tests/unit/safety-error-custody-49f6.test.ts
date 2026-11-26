import test from "node:test";
import assert from "node:assert/strict";
import {
  classifyProviderError,
  PROVIDER_ERROR_TYPES,
} from "../../open-sse/services/errorClassifier.ts";
import { isProviderSafetyRefusalBody } from "../../open-sse/utils/providerSafety.ts";
import { inspectCredentialRefresh } from "../../open-sse/handlers/chatCore/skipCredentialRefresh.ts";

const stop = {
  message: "synthetic stop",
  type: "invalid_request_error",
  code: "misalignment_policy_violation",
};

test("replay_49f6_safety structured upstream body outranks raw message for health", () => {
  assert.equal(
    classifyProviderError(403, "synthetic stop", "codex", { error: stop }),
    PROVIDER_ERROR_TYPES.PROVIDER_SAFETY_REFUSAL
  );
});

test("nested Responses safety is recognized independent of the routing flag", async () => {
  const body = { response: { error: stop } };
  assert.equal(isProviderSafetyRefusalBody(403, body), true);
});

test("nested Responses safety skips credential refresh independently", async () => {
  const body = { response: { error: stop } };
  assert.equal(
    (await inspectCredentialRefresh("codex", Response.json(body, { status: 403 }))).decision,
    "skip"
  );
});

test("direct credential check leaves ordinary response body readable", async () => {
  const response = Response.json({ error: { message: "expired" } }, { status: 403 });
  const result = await inspectCredentialRefresh("codex", response);
  assert.equal(result.decision, "refresh");
  assert.equal(response.bodyUsed, true);
  assert.deepEqual(await result.response.json(), { error: { message: "expired" } });
});

test("uninspected oversized upstream error cannot authorize credential refresh", async () => {
  const response = new Response("x", { status: 403, headers: { "content-length": "999999999" } });
  assert.equal((await inspectCredentialRefresh("codex", response)).decision, "indeterminate");
});

test("stalled direct Codex credential check terminates within inspection deadline", async () => {
  let controller: ReadableStreamDefaultController<Uint8Array> | undefined;
  let cancellations = 0;
  const body = new ReadableStream<Uint8Array>(
    {
      start(value) {
        controller = value;
      },
      cancel() {
        cancellations++;
      },
    },
    { highWaterMark: 0 }
  );
  const response = new Response(body, { status: 403 });
  const check = inspectCredentialRefresh("codex", response);
  let timer: ReturnType<typeof setTimeout> | undefined;
  try {
    const deadline = new Promise<"timeout">((resolve) => {
      timer = setTimeout(() => resolve("timeout"), 5300);
    });
    const result = await Promise.race([check, deadline]);
    assert.notEqual(result, "timeout");
    assert.equal(typeof result === "string" ? result : result.decision, "indeterminate");
    assert.equal(cancellations, 1);
    assert.throws(() => controller!.close(), { code: "ERR_INVALID_STATE" });
  } finally {
    clearTimeout(timer);
    if (!cancellations) controller?.close();
    await check;
  }
});

test("safety-bearing response body cannot be masked by ordinary structured details", () => {
  assert.equal(
    classifyProviderError(403, { error: stop }, "codex", {
      error: { code: "forbidden", message: "ordinary" },
    }),
    PROVIDER_ERROR_TYPES.PROVIDER_SAFETY_REFUSAL
  );
});

test("root error precedence and conflicting status are preserved", () => {
  const body = { error: { code: "forbidden", message: "ordinary" }, response: { error: stop } };
  assert.equal(isProviderSafetyRefusalBody(403, body), false);
  assert.equal(isProviderSafetyRefusalBody(429, { error: stop }), false);
  assert.equal(
    classifyProviderError(403, "ordinary", "codex", body),
    PROVIDER_ERROR_TYPES.FORBIDDEN
  );
});
