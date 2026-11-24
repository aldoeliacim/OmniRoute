import test from "node:test";
import assert from "node:assert/strict";
import {
  OPENAI_CHAT_ERROR_FRAME,
  withEarlyStreamKeepalive,
} from "../../open-sse/utils/earlyStreamKeepalive.ts";

async function parseOpenAIError(response: Response): Promise<Record<string, unknown>> {
  const text = await response.text();
  for (const block of text.split("\n\n")) {
    const line = block.split("\n").find((candidate) => candidate.startsWith("data: "));
    if (!line) continue;
    const payload = JSON.parse(line.slice(6)) as Record<string, unknown>;
    if (payload.error && typeof payload.error === "object") return payload;
  }
  throw new Error("OpenAI-compatible stream contained no error payload");
}

test("pre-header 403 remains an HTTP 403 with its canonical error payload", async () => {
  const upstream = new Response(
    JSON.stringify({
      error: {
        message: "synthetic forbidden control",
        type: "invalid_request_error",
        code: "synthetic_named_code",
      },
    }),
    { status: 403, headers: { "content-type": "application/json" } }
  );

  const result = await withEarlyStreamKeepalive(Promise.resolve(upstream), {
    thresholdMs: 1_000,
    errorFrame: OPENAI_CHAT_ERROR_FRAME,
  });

  assert.equal(result.status, 403);
  assert.deepEqual(await result.json(), {
    error: {
      message: "synthetic forbidden control",
      type: "invalid_request_error",
      code: "synthetic_named_code",
    },
  });
});

test("post-header 403 becomes a parser-visible in-band error without inventing an HTTP status", async () => {
  const delayed = new Promise<Response>((resolve) =>
    setTimeout(
      () =>
        resolve(
          new Response(
            JSON.stringify({
              error: {
                message: "synthetic forbidden control",
                type: "invalid_request_error",
                code: "synthetic_named_code",
              },
            }),
            { status: 403, headers: { "content-type": "application/json" } }
          )
        ),
      20
    )
  );

  const result = await withEarlyStreamKeepalive(delayed, {
    thresholdMs: 1,
    intervalMs: 50,
    errorFrame: OPENAI_CHAT_ERROR_FRAME,
  });

  assert.equal(result.status, 200);
  assert.deepEqual(await parseOpenAIError(result), {
    error: {
      message: "synthetic forbidden control",
      type: "invalid_request_error",
      code: "synthetic_named_code",
    },
    status_code: 403,
  });
});

test("post-header ordinary errors preserve their own status semantics in the payload", async () => {
  for (const status of [401, 429, 503]) {
    const delayed = new Promise<Response>((resolve) =>
      setTimeout(
        () =>
          resolve(
            Response.json(
              {
                error: {
                  message: `synthetic ${status}`,
                  type: "provider_error",
                  code: `e_${status}`,
                },
              },
              { status }
            )
          ),
        20
      )
    );
    const result = await withEarlyStreamKeepalive(delayed, {
      thresholdMs: 1,
      intervalMs: 50,
      errorFrame: OPENAI_CHAT_ERROR_FRAME,
    });
    assert.equal(result.status, 200);
    assert.deepEqual(await parseOpenAIError(result), {
      error: {
        message: `synthetic ${status}`,
        type: "provider_error",
        code: `e_${status}`,
      },
      status_code: status,
    });
  }
});

test("valid SSE and client cancellation controls remain unchanged", async () => {
  const valid = new Response('data: {"choices":[{"delta":{"content":"ok"}}]}\n\ndata: [DONE]\n\n', {
    headers: { "content-type": "text/event-stream" },
  });
  const delayedValid = new Promise<Response>((resolve) => setTimeout(() => resolve(valid), 20));
  const result = await withEarlyStreamKeepalive(delayedValid, {
    thresholdMs: 1,
    intervalMs: 50,
    errorFrame: OPENAI_CHAT_ERROR_FRAME,
  });
  const text = await result.text();
  assert.match(text, /"content":"ok"/);
  assert.doesNotMatch(text, /"error"/);

  const controller = new AbortController();
  const pending = withEarlyStreamKeepalive(new Promise<Response>(() => {}), {
    thresholdMs: 1,
    intervalMs: 50,
    signal: controller.signal,
    errorFrame: OPENAI_CHAT_ERROR_FRAME,
  });
  const cancelled = await pending;
  controller.abort();
  const cancelledText = await cancelled.text();
  assert.doesNotMatch(cancelledText, /"error"/);
  assert.match(cancelledText, /keepalive/);
});
