import assert from "node:assert/strict";
import test from "node:test";
import { MuseCodeExecutor } from "../../open-sse/executors/muse-code.ts";
import { parseUpstreamError } from "../../open-sse/utils/error.ts";
import { readNonStreamingResponseBody } from "../../open-sse/handlers/chatCore/nonStreamingResponseBody.ts";
import { executeWithUpstreamStartTimeout } from "../../open-sse/handlers/chatCore/upstreamTimeouts.ts";

const phrase = "Muse Code subscriptions cover requests from the Muse Code client only.";
const input = {
  model: "muse-spark-1.3-contributor",
  body: { input: "independent synthetic request" },
  stream: false,
  credentials: { apiKey: "synthetic-review-key" },
};
const originalFetch = globalThis.fetch;
test.afterEach(() => {
  globalThis.fetch = originalFetch;
});

for (const code of [
  "cyber_policy",
  "content_policy_violation",
  "misalignment_policy_violation",
  "account_deactivated",
  "invalid_api_key",
]) {
  test(`preserve canonical parent ${code} with nested empty code`, async () => {
    const payload = { code, error: { code: "", type: "permission_error", message: phrase } };
    const response = new Response(JSON.stringify(payload), {
      status: 403,
      headers: { "retry-after": "60" },
    });
    const before = await parseUpstreamError(response.clone(), "muse-code");
    assert.equal(
      before.errorCode,
      code,
      "canonical parser treats parent code as authoritative fallback"
    );
    globalThis.fetch = async () => response;
    const result = await new MuseCodeExecutor().execute(input);
    assert.equal(
      result.response,
      response,
      "must not project over an existing explicit protocol code"
    );
    assert.deepEqual(await result.response.json(), payload);
  });
}
for (const [name, payload] of [
  [
    "ordinary nested safety",
    { error: { code: "cyber_policy", type: "invalid_request_error", message: phrase } },
  ],
  [
    "unknown structured code",
    { error: { code: "future_denial", type: "permission_error", message: phrase } },
  ],
  ["malformed nonmatching body", '{"error":{"message":"Muse Code subscriptions cover requests'],
  ["valid JSON string", JSON.stringify(phrase)],
  ["JSON array", [{ error: { message: phrase } }]],
  ["null body", null],
] as const) {
  test(`unmatched control preserves original response: ${name}`, async () => {
    const text = typeof payload === "string" ? payload : JSON.stringify(payload);
    const response = new Response(text, {
      status: 403,
      headers: { "x-synthetic-control": name, "retry-after": "60" },
    });
    globalThis.fetch = async () => response;
    const result = await new MuseCodeExecutor().execute(input);
    assert.equal(result.response, response);
    assert.equal(response.bodyUsed, false);
    assert.equal(await result.response.text(), text);
    assert.equal(result.response.headers.get("retry-after"), "60");
  });
}

test("inspection body failure retains the known HTTP 403 instead of throwing a transport error", async () => {
  let controller!: ReadableStreamDefaultController<Uint8Array>;
  const response = new Response(
    new ReadableStream<Uint8Array>(
      {
        start(c) {
          controller = c;
        },
      },
      { highWaterMark: 0 }
    ),
    { status: 403 }
  );
  let calls = 0;
  globalThis.fetch = async () => {
    calls++;
    return response;
  };
  const promise = new MuseCodeExecutor().execute(input);
  // Error the actual response body only after fetch has returned its headers.
  setTimeout(() => controller.error(new TypeError("synthetic upstream body interrupted")), 20);
  const result = await promise;
  assert.equal(result.response, response);
  assert.equal(result.response.status, 403);
  assert.equal(calls, 1);
});

test("declared over-cap 403 reaches the native body-size gate without eagerly buffering the body", async () => {
  let pulls = 0;
  const body = new ReadableStream<Uint8Array>(
    {
      pull(c) {
        pulls++;
        c.enqueue(new Uint8Array(65536).fill(120));
        if (pulls === 16) c.close();
      },
    },
    { highWaterMark: 0 }
  );
  const response = new Response(body, {
    status: 403,
    headers: { "content-type": "application/json", "content-length": "67108865" },
  });
  globalThis.fetch = async () => response;
  const result = await new MuseCodeExecutor().execute(input);
  await assert.rejects(readNonStreamingResponseBody(result.response, "application/json", false), {
    name: "NonStreamingResponseTooLargeError",
  });
  assert.equal(
    pulls,
    0,
    `the native declared-size refusal must precede body reads; observed ${pulls} pulls`
  );
  void response.body?.cancel("review-owned completion").catch(() => {});
});

test("actual start-timeout wrapper retains request-abort custody during inspection", async () => {
  const client = new AbortController();
  let dispatched = false;
  let transportAborted = false;
  let finishHeaders!: () => void;
  const headers = new Promise<void>((r) => {
    finishHeaders = r;
  });
  globalThis.fetch = async (_url, init) => {
    dispatched = true;
    const body = new ReadableStream<Uint8Array>({
      start(c) {
        init!.signal!.addEventListener(
          "abort",
          () => {
            transportAborted = true;
            c.error(init!.signal!.reason);
          },
          { once: true }
        );
      },
    });
    finishHeaders();
    return new Response(body, { status: 403 });
  };
  const executor = new MuseCodeExecutor();
  const result = executeWithUpstreamStartTimeout({
    executor,
    provider: "muse-code",
    model: input.model,
    connectionTimeoutMs: 500,
    signal: client.signal,
    execute: (signal) => executor.execute({ ...input, signal }),
  });
  await headers;
  // In the base the executor may already have returned; in the candidate it is inspecting.
  client.abort(new DOMException("Synthetic client abort", "AbortError"));
  await result.catch((error) => assert.equal(error.name, "AbortError"));
  assert.equal(dispatched, true);
  assert.equal(transportAborted, true);
});
