import test from "node:test";
import assert from "node:assert/strict";
import {
  runNonStreamingProviderLeg,
  type ProviderLegInput,
} from "../../open-sse/handlers/chatCore/nonStreamingProviderLeg.ts";
import { classifyProviderBreakerResult } from "../../src/sse/handlers/chatPredicates.ts";
import {
  isRequestScopedUpstreamFailure,
  shouldRecordProviderBreakerFailure,
} from "../../open-sse/services/combo/comboPredicates.ts";
import { CircuitBreaker } from "../../src/shared/utils/circuitBreaker.ts";
import { resetDbInstance } from "../../src/lib/db/core.ts";

test.after(() => resetDbInstance());

function makeInput(args: unknown, phase: "initial" | "follow-up" = "initial"): ProviderLegInput {
  const body = {
    id: "chatcmpl-tool-json-replay",
    object: "chat.completion",
    model: "test-model",
    choices: [
      {
        index: 0,
        message: {
          role: "assistant",
          content: null,
          tool_calls: [
            { id: "call_probe", type: "function", function: { name: "Read", arguments: args } },
          ],
        },
        finish_reason: "tool_calls",
      },
    ],
    usage: { prompt_tokens: 10, completion_tokens: 5, total_tokens: 15 },
  };
  return {
    phase,
    sourceBody: { model: "test-model", messages: [{ role: "user", content: "Read a test file." }] },
    allowAccountRotation: false,
    allowModelFallback: false,
    executeProviderRequest: async () => ({
      response: new Response(JSON.stringify(body), {
        headers: { "content-type": "application/json" },
      }),
      url: "https://upstream.invalid/v1/chat/completions",
      headers: {},
      transformedBody: {},
    }),
    setRequestWireState: () => {},
    provider: "codex",
    model: "test-model",
    connectionId: "test-tool-json",
    sourceFormat: "claude",
    targetFormat: "openai",
    clientResponseFormat: "claude",
  };
}

for (const [label, args] of [
  ["truncated string", '{"file_path":"private-value'],
  ["invalid JSON", '{"file_path":}'],
  ["array", "[]"],
  ["scalar", "42"],
  ["null", "null"],
  ["empty string", ""],
  ["whitespace", "   "],
  ["actual null", null],
  ["missing", undefined],
] as const) {
  test(`${label} arguments return a structured request-scoped error, never executable guessed input`, async () => {
    const result = await runNonStreamingProviderLeg(makeInput(args));
    assert.equal(result.kind, "error");
    if (result.kind !== "error") return;
    assert.equal(result.result.status, 502);
    assert.equal(result.result.errorCode, "upstream_invalid_tool_arguments");
    const body = await result.result.response.json();
    assert.equal(body.error.code, "upstream_invalid_tool_arguments");
    assert.ok(body.error.message.length > 0);
    assert.equal(JSON.stringify(body).includes("private-value"), false);
    assert.equal(body.content, undefined);
    assert.equal(result.usage?.completion_tokens, 5);
    assert.equal(result.receipt.httpStatus, 502);
    assert.equal(isRequestScopedUpstreamFailure({ code: result.result.errorCode }), true);
    assert.equal(classifyProviderBreakerResult(result.result, false, false), "ignore");
    assert.equal(
      shouldRecordProviderBreakerFailure({
        isStreamReadinessFailure: false,
        status: 502,
        sameProviderNext: false,
        requestScopedFailure: isRequestScopedUpstreamFailure({ code: result.result.errorCode }),
      }),
      false
    );
  });
}

test("follow-up translation failure is contained too", async () => {
  const result = await runNonStreamingProviderLeg(makeInput('{"file_path":"cut', "follow-up"));
  assert.equal(result.kind, "error");
  if (result.kind === "error")
    assert.equal(result.result.errorCode, "upstream_invalid_tool_arguments");
});

for (const args of ["{}", {}]) {
  test(`explicit empty object (${typeof args}) remains a valid zero-argument tool call`, async () => {
    const result = await runNonStreamingProviderLeg(makeInput(args));
    assert.equal(result.kind, "ok");
    if (result.kind !== "ok") return;
    const blocks = result.response.content as { type: string; input?: unknown }[];
    assert.deepEqual(blocks.find((block) => block.type === "tool_use")?.input, {});
  });
}

test("repeated malformed responses do not open the provider breaker; valid tool input still survives", async () => {
  const breaker = new CircuitBreaker("test-invalid-tool-json", { failureThreshold: 2 });
  breaker.reset();
  for (let i = 0; i < 4; i++) {
    const result = await breaker.execute(
      () => runNonStreamingProviderLeg(makeInput('{"file_path":"cut')),
      {
        classifyResult: (leg) =>
          leg.kind === "error"
            ? classifyProviderBreakerResult(leg.result, false, false)
            : "success",
      }
    );
    assert.equal(result.kind, "error");
  }
  assert.equal(breaker.getStatus().state, "CLOSED");
  assert.equal(breaker.getStatus().failureCount, 0);
  const healthy = await runNonStreamingProviderLeg(makeInput('{"file_path":"/test/file.txt"}'));
  assert.equal(healthy.kind, "ok");
  if (healthy.kind !== "ok") return;
  const blocks = healthy.response.content as { type: string; input?: unknown }[];
  assert.deepEqual(blocks.find((block) => block.type === "tool_use")?.input, {
    file_path: "/test/file.txt",
  });
});

test("genuine upstream failures still trip the provider breaker", async () => {
  const breaker = new CircuitBreaker("test-real-upstream-outage", { failureThreshold: 2 });
  breaker.reset();
  for (let i = 0; i < 2; i++) {
    const input = makeInput("{}");
    input.executeProviderRequest = async () => ({
      response: new Response(JSON.stringify({ error: { message: "upstream unavailable" } }), {
        status: 503,
        headers: { "content-type": "application/json" },
      }),
      url: "https://upstream.invalid/v1/chat/completions",
      headers: {},
      transformedBody: {},
    });
    const result = await breaker.execute(() => runNonStreamingProviderLeg(input), {
      classifyResult: (leg) =>
        leg.kind === "error" ? classifyProviderBreakerResult(leg.result, false, false) : "success",
    });
    assert.equal(result.kind, "error");
  }
  assert.equal(breaker.getStatus().state, "OPEN");
});
