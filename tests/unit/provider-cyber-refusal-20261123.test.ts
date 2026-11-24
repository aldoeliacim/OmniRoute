import assert from "node:assert/strict";
import fs from "node:fs";
import os from "node:os";
import path from "node:path";
import test, { mock } from "node:test";

const dataDir = fs.mkdtempSync(path.join(os.tmpdir(), "cyber-refusal-20261123-"));
process.env.DATA_DIR = dataDir;
process.env.API_KEY_SECRET = "offline-cyber-refusal-fixture";
process.env.DISABLE_SQLITE_AUTO_BACKUP = "true";
process.env.PROVIDER_SAFETY_STOPS_TERMINAL = "true";
const network = mock.method(globalThis, "fetch", async () => {
  throw new Error("Unexpected transport in offline cyber-refusal test");
});
const { matchProviderSafetyStop, classifyProviderSafetyError } =
  await import("../../open-sse/utils/providerSafety.ts");
const { parseUpstreamError, createErrorResult } = await import("../../open-sse/utils/error.ts");
const { normalizeStreamFailurePayload } = await import("../../open-sse/utils/streamErrorFormat.ts");
const { encodeResponseSseEvent } = await import("../../open-sse/executors/codex.ts");
const { classifyProviderError, PROVIDER_ERROR_TYPES } =
  await import("../../open-sse/services/errorClassifier.ts");
const { handleComboChat } = await import("../../open-sse/services/combo.ts");
const { getComboTrace } = await import("../../open-sse/services/combo/decisionTrace.ts");
const { resetDbInstance } = await import("../../src/lib/db/core.ts");
const { ensureStreamReadiness } = await import("../../open-sse/utils/streamReadiness.ts");
const { shouldSkipCredentialRefresh } =
  await import("../../open-sse/handlers/chatCore/skipCredentialRefresh.ts");
const { withEarlyStreamKeepalive, OPENAI_RESPONSES_ERROR_FRAME } =
  await import("../../open-sse/utils/earlyStreamKeepalive.ts");

// Synthetic copy of the retained error fields only; no conversation or credentials.
const message =
  "This content was flagged for possible cybersecurity risk. If this seems wrong, try rephrasing your request. If you’re doing authorized security work that requires more cyber permissive safeguards, apply for Daybreak access via https://platform.openai.com/settings/organization/status-and-access before retrying.";
const error = { message, type: "invalid_request", code: "" };
const expected = { status: 400, code: "provider_safety_rejection" };
const log = { info() {}, warn() {}, debug() {}, error() {} };
let invocation = 0;
function sse(payload: unknown) {
  return new Response(`data: ${JSON.stringify(payload)}\n\n`, {
    status: 200,
    headers: { "content-type": "text/event-stream" },
  });
}
function success() {
  return Response.json({
    choices: [{ message: { role: "assistant", content: "OK" }, finish_reason: "stop" }],
  });
}

for (const code of ["", null, undefined]) {
  test(`retained cyber refusal (${String(code)}) receives only a local classification`, () => {
    assert.deepEqual(matchProviderSafetyStop({ ...error, code }), expected);
    assert.deepEqual(classifyProviderSafetyError({ ...error, code }), expected);
  });
  test(`cyber refusal (${String(code)}) survives HTTP, SSE and Codex WS projection`, async () => {
    const raw = { ...error, code };
    for (const body of [{ error: raw }, { response: { error: raw } }]) {
      const parsed = await parseUpstreamError(Response.json(body, { status: 400 }), "codex");
      assert.equal(parsed.errorCode, expected.code);
      assert.equal(parsed.errorType, "invalid_request_error");
      const projected = createErrorResult(
        parsed.statusCode,
        parsed.message,
        parsed.retryAfterMs,
        parsed.errorCode,
        parsed.errorType,
        parsed.responseBody
      );
      assert.equal((await projected.response.json()).error.code, expected.code);
      // Passthrough deliberately preserves the sanitized upstream shape, including empty code.
      const passthrough = createErrorResult(
        parsed.statusCode,
        parsed.message,
        parsed.retryAfterMs,
        parsed.errorCode,
        parsed.errorType,
        parsed.responseBody,
        { passthrough: true }
      );
      const passthroughBody = await passthrough.response.json();
      const passthroughError = passthroughBody.error ?? passthroughBody.response.error;
      assert.equal(passthroughError.message, message);
      assert.equal(passthroughError.type, "invalid_request");
      assert.equal(passthroughError.code, code === "" ? "" : undefined);
      assert.equal(normalizeStreamFailurePayload(body)?.code, expected.code);
    }
    const ws = encodeResponseSseEvent(JSON.stringify({ type: "error", error: raw }));
    assert.equal(ws.terminal, true);
    const frame = JSON.parse(ws.sse.split("data: ")[1]!.trim());
    assert.equal(frame.type, "response.failed");
    assert.equal(frame.response.error.code, expected.code);
    assert.equal(normalizeStreamFailurePayload(frame)?.status, 400);
  });
}

test("cyber refusal is not account health even when routing flag is off", () => {
  delete process.env.PROVIDER_SAFETY_STOPS_TERMINAL;
  try {
    assert.equal(classifyProviderSafetyError(error), null);
    assert.equal(
      classifyProviderError(400, { error }, "codex"),
      PROVIDER_ERROR_TYPES.PROVIDER_SAFETY_REFUSAL
    );
  } finally {
    process.env.PROVIDER_SAFETY_STOPS_TERMINAL = "true";
  }
});

test("exact message and structured type/code/status bounds reject near matches", () => {
  for (const changed of [
    { message: `Quoted: ${message}` },
    { message: `${message} extra` },
    { message: "This content was flagged for possible cybersecurity risk." },
    { message: message.replace("you’re", "you're") },
    { message: { text: message } },
    { type: "server_error" },
    { type: "permission_error" },
    { type: "invalid_request_error" },
    { type: undefined },
    { code: "invalid_api_key" },
    { code: "bad_request" },
    { code: "invalid_request" },
    { code: [] },
    ...[200, 401, 429, 500, 502, 503, "400"].map((status) => ({ status })),
  ])
    assert.equal(matchProviderSafetyStop({ ...error, ...changed }), null);
});

for (const strategy of ["priority", "round-robin", "pipeline"]) {
  for (const streamed of [false, true]) {
    test(`${strategy}: ${streamed ? "stream" : "HTTP"} cyber refusal is terminal before alternate dispatch`, async () => {
      const id = `offline-cyber-${++invocation}`;
      let calls = 0;
      const response = await handleComboChat({
        invocationId: id,
        body: { stream: streamed, messages: [{ role: "user", content: "synthetic fixture" }] },
        combo: {
          name: id,
          strategy,
          models: ["codex/fixture", "openai/fixture"],
          config: { maxRetries: 2, maxSetRetries: 2, retryDelayMs: 0, setRetryDelayMs: 0 },
        },
        settings: {},
        allCombos: [],
        log,
        handleSingleModel: async (body) => {
          if (++calls > 1) return success();
          // Pipeline intermediate steps deliberately request JSON, even for streaming clients.
          return body.stream
            ? sse({ type: "response.failed", response: { status: "failed", error } })
            : Response.json({ error }, { status: 400 });
        },
      });
      const body = await response.text();
      assert.equal(calls, 1, "no retry or fallback after cyber refusal");
      assert.equal(response.status, 400);
      assert.equal(getComboTrace(id)?.terminal?.errorClass, "safety_rejection");
      if (streamed && strategy !== "pipeline")
        assert.equal(JSON.parse(body).error.code, expected.code);
      else assert.deepEqual(JSON.parse(body), { error });
    });
  }
}

test("cyber refusal at readiness and committed keepalive retains a terminal envelope", async () => {
  const ready = await ensureStreamReadiness(sse({ error }), {
    timeoutMs: 2000,
    provider: "codex",
    model: "fixture",
    log,
  });
  assert.equal(ready.ok, false);
  if (!ready.ok) {
    assert.equal(ready.code, expected.code);
    assert.equal(ready.response.status, 400);
  }
  assert.equal(
    await shouldSkipCredentialRefresh("codex", Response.json({ error }, { status: 400 })),
    true
  );
  const pending = new Promise<Response>((resolve) =>
    setTimeout(() => resolve(Response.json({ error }, { status: 400 })), 40)
  );
  const kept = await withEarlyStreamKeepalive(pending, {
    thresholdMs: 5,
    intervalMs: 1000,
    errorFrame: OPENAI_RESPONSES_ERROR_FRAME,
  });
  assert.equal(kept.status, 200);
  const text = await kept.text();
  const frames = [...text.matchAll(/^data: (.+)$/gm)].map((match) => JSON.parse(match[1]!));
  assert.equal(frames.at(-1)?.type, "response.failed");
  assert.equal(frames.at(-1)?.response.error.code, expected.code);
});

for (const streamed of [false, true]) {
  test(`nested execute cyber refusal (${streamed}) stops parent and child siblings`, async () => {
    const id = `offline-cyber-nested-${++invocation}`;
    const child = {
      name: `${id}-child`,
      strategy: "priority",
      models: ["codex/fixture", "openai/fixture"],
    };
    let calls = 0;
    const result = await handleComboChat({
      invocationId: id,
      body: { stream: streamed, messages: [{ role: "user", content: "synthetic fixture" }] },
      combo: {
        name: id,
        strategy: "priority",
        models: [{ kind: "combo-ref", comboName: child.name }, "openai/other"],
        config: {
          nestedComboMode: "execute",
          maxRetries: 2,
          maxSetRetries: 2,
          retryDelayMs: 0,
          setRetryDelayMs: 0,
        },
      },
      settings: {},
      allCombos: [child],
      log,
      handleSingleModel: async () =>
        ++calls > 1
          ? success()
          : streamed
            ? sse({ type: "response.failed", response: { status: "failed", error } })
            : Response.json({ error }, { status: 400 }),
    });
    await result.text();
    assert.equal(calls, 1);
    assert.equal(result.status, 400);
    assert.equal(getComboTrace(id)?.terminal?.errorClass, "safety_rejection");
  });
}

for (const mode of ["fusion", "hedge", "chaos"]) {
  test(`${mode}: cyber refusal cancels an admitted sibling without a replacement dispatch`, async () => {
    const id = `offline-cyber-concurrent-${++invocation}`;
    let calls = 0;
    let aborted = false;
    let release!: (value: Response) => void;
    const held = new Promise<Response>((resolve) => {
      release = resolve;
    });
    try {
      const result = await handleComboChat({
        invocationId: id,
        body: { messages: [{ role: "user", content: "synthetic fixture" }] },
        combo: {
          name: id,
          strategy: mode === "fusion" ? "fusion" : "priority",
          models: ["codex/fixture", "openai/fixture"],
          config: {
            maxRetries: 2,
            maxSetRetries: 2,
            retryDelayMs: 0,
            setRetryDelayMs: 0,
            ...(mode === "hedge"
              ? { zeroLatencyOptimizationsEnabled: true, hedging: true, hedgeDelayMs: 1 }
              : {}),
            ...(mode === "chaos" ? { chaos: { enabled: true } } : {}),
          },
        },
        settings: {},
        allCombos: [],
        log,
        handleSingleModel: async (_body, _model, target) => {
          if (++calls === 1) {
            assert.ok(target?.modelAbortSignal);
            target.modelAbortSignal.addEventListener(
              "abort",
              () => {
                aborted = true;
                release(new Response("cancelled", { status: 499 }));
              },
              { once: true }
            );
            return held;
          }
          return Response.json({ error }, { status: 400 });
        },
      });
      assert.equal(result.status, 400);
      assert.deepEqual(await result.json(), { error });
      assert.equal(calls, 2);
      assert.equal(aborted, true);
      assert.equal(getComboTrace(id)?.terminal?.errorClass, "safety_rejection");
    } finally {
      release(new Response("teardown", { status: 499 }));
    }
  });
}

test("default-off cyber refusal retains ordinary routing without enabling the flag", async () => {
  delete process.env.PROVIDER_SAFETY_STOPS_TERMINAL;
  try {
    let calls = 0;
    const result = await handleComboChat({
      body: { messages: [{ role: "user", content: "synthetic fixture" }] },
      combo: {
        name: "offline-cyber-default-off",
        strategy: "priority",
        models: ["codex/fixture", "openai/fixture"],
        config: { maxRetries: 0, retryDelayMs: 0 },
      },
      settings: {},
      allCombos: [],
      log,
      handleSingleModel: async () =>
        ++calls === 1 ? Response.json({ error }, { status: 400 }) : success(),
    });
    assert.equal(result.status, 200);
    assert.equal(calls, 2);
  } finally {
    process.env.PROVIDER_SAFETY_STOPS_TERMINAL = "true";
  }
});

test.after(() => {
  resetDbInstance();
  // Combo telemetry may still settle after an already-running sibling is cancelled.
  // Keep this private disposable directory until the enclosing sandbox is retired.
  assert.equal(network.mock.callCount(), 0);
  network.mock.restore();
});
