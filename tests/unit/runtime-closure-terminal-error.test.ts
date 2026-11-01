import test from "node:test";
import assert from "node:assert/strict";
import { parseSSEToResponsesOutput } from "../../open-sse/handlers/sseParser.ts";
import {
  runNonStreamingProviderLeg,
  type ProviderLegInput,
} from "../../open-sse/handlers/chatCore/nonStreamingProviderLeg.ts";
import { classifyProviderBreakerResult } from "../../src/sse/handlers/chatPredicates.ts";
import { resetDbInstance } from "../../src/lib/db/core.ts";

test.after(() => resetDbInstance());
const rejection = {
  code: "bad_request",
  type: "invalid_request_error",
  message:
    "This request was blocked by our safety systems. Reason: Potentially unintended activity.",
};
const prefix = [
  {
    type: "response.created",
    response: { id: "resp-fixture", object: "response", status: "in_progress", output: [] },
  },
  {
    type: "response.output_item.added",
    output_index: 0,
    item: {
      id: "fc-fixture",
      type: "function_call",
      call_id: "call-fixture",
      name: "Read",
      arguments: "",
    },
  },
  {
    type: "response.function_call_arguments.delta",
    output_index: 0,
    delta: '{"file_path":"not-complete',
  },
];
const sse = (events: object[]) =>
  events.map((event) => `data: ${JSON.stringify(event)}\n\n`).join("");
function input(raw: string): ProviderLegInput {
  return {
    phase: "initial",
    sourceBody: { model: "fixture", messages: [] },
    allowAccountRotation: false,
    allowModelFallback: false,
    executeProviderRequest: async () => ({
      response: new Response(raw, { headers: { "content-type": "text/event-stream" } }),
      url: "https://upstream.invalid",
      headers: {},
      transformedBody: { stream: true },
    }),
    setRequestWireState: () => {},
    provider: "codex",
    model: "fixture",
    connectionId: "fixture-conn",
    sourceFormat: "claude",
    clientResponseFormat: "claude",
    targetFormat: "openai-responses",
    upstreamStream: true,
  };
}
for (const errorFrame of [{ type: "error", error: rejection }, { error: rejection }]) {
  test(`a ${"type" in errorFrame ? "typed" : "bare"} upstream error dominates partial tool JSON`, async () => {
    const raw = sse([...prefix, errorFrame]);
    const parsed = parseSSEToResponsesOutput(raw, "fixture");
    assert.equal(parsed?.status, "failed");
    assert.deepEqual(parsed?.error, rejection);
    const leg = await runNonStreamingProviderLeg(input(raw));
    assert.equal(leg.kind, "error");
    if (leg.kind !== "error") return;
    assert.equal(leg.result.status, 400);
    assert.equal(leg.result.errorType, "invalid_request_error");
    assert.notEqual(leg.result.errorCode, "upstream_invalid_tool_arguments");
    assert.equal(classifyProviderBreakerResult(leg.result, false, false), "ignore");
    const body = await leg.result.response.json();
    assert.match(body.error.message, /Potentially unintended activity/);
    assert.equal(body.content, undefined);
    assert(!JSON.stringify(body).includes("not-complete"));
  });
}

test("a failed terminal snapshot is preserved before tool conversion", async () => {
  const leg = await runNonStreamingProviderLeg(
    input(
      sse([
        ...prefix,
        {
          type: "response.failed",
          response: {
            id: "resp-fixture",
            object: "response",
            status: "failed",
            error: rejection,
            output: [],
          },
        },
      ])
    )
  );
  assert.equal(leg.kind, "error");
  if (leg.kind !== "error") return;
  assert.equal(leg.result.status, 400);
  assert.match((await leg.result.response.json()).error.message, /Potentially unintended activity/);
});

test("an error-only stream needs no prior response snapshot", () => {
  const parsed = parseSSEToResponsesOutput(sse([{ type: "error", error: rejection }]), "fixture");
  assert.equal(parsed?.status, "failed");
  assert.deepEqual(parsed?.error, rejection);
});

test("a later generic terminal failure cannot hide a specific upstream rejection", () => {
  const parsed = parseSSEToResponsesOutput(
    sse([
      ...prefix,
      { type: "error", error: rejection },
      {
        type: "response.failed",
        response: {
          id: "resp-fixture",
          status: "failed",
          error: { type: "server_error", code: "server_error", message: "Upstream failure" },
          output: [],
        },
      },
    ]),
    "fixture"
  );
  assert.deepEqual(parsed?.error, rejection);
});

test("the first of two root errors is retained", () => {
  const parsed = parseSSEToResponsesOutput(
    sse([
      ...prefix,
      { type: "error", error: rejection },
      { type: "error", error: { type: "server_error", message: "generic later failure" } },
    ]),
    "fixture"
  );
  assert.deepEqual(parsed?.error, rejection);
});

test("a genuine buffered 503 still counts as a provider failure", async () => {
  const leg = await runNonStreamingProviderLeg(
    input(
      sse([
        ...prefix,
        {
          type: "error",
          error: {
            type: "server_error",
            code: "server_is_overloaded",
            status_code: 503,
            message: "Upstream unavailable",
          },
        },
      ])
    )
  );
  assert.equal(leg.kind, "error");
  if (leg.kind !== "error") return;
  assert.equal(leg.result.status, 503);
  assert.equal(classifyProviderBreakerResult(leg.result, false, false), "failure");
});

test("healthy completed tool calls remain usable", async () => {
  const leg = await runNonStreamingProviderLeg(
    input(
      sse([
        ...prefix,
        {
          type: "response.completed",
          response: {
            id: "resp-fixture",
            object: "response",
            status: "completed",
            output: [
              {
                type: "function_call",
                id: "fc-fixture",
                call_id: "call-fixture",
                name: "Read",
                arguments: '{"file_path":"/test/file.txt"}',
              },
            ],
            usage: { input_tokens: 10, output_tokens: 5 },
          },
        },
      ])
    )
  );
  assert.equal(leg.kind, "ok");
  if (leg.kind !== "ok") return;
  const content = leg.response.content as { type: string; input?: unknown }[];
  assert.deepEqual(content.find((block) => block.type === "tool_use")?.input, {
    file_path: "/test/file.txt",
  });
});

test("upstream stack paths and diagnostic siblings never reach public errors", async () => {
  const leg = await runNonStreamingProviderLeg(
    input(
      sse([
        ...prefix,
        {
          type: "error",
          error: {
            ...rejection,
            message: "Request was rejected\n at /srv/private/provider.js:1:2",
            stack: "/srv/private/provider.js",
            diagnostics: { detail: "internal-only-diagnostic" },
          },
        },
      ])
    )
  );
  assert.equal(leg.kind, "error");
  if (leg.kind !== "error") return;
  assert.doesNotMatch(
    await leg.result.response.text(),
    /provider\.js|internal-only-diagnostic|"stack"|"diagnostics"/
  );
});
