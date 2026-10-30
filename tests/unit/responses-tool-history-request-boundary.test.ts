import test from "node:test";
import assert from "node:assert/strict";

import { createChatPipelineHarness } from "../integration/_chatPipelineHarness.ts";

const harness = await createChatPipelineHarness("responses-tool-history-boundary");
const { handleChat, buildRequest, resetStorage, seedConnection } = harness;

const malformedArguments = "{private_argument:do-not-echo}";
const privateCallId = "call_private_do_not_echo";

async function post(input: unknown[], stream: boolean) {
  await seedConnection("codex", {
    apiKey: "synthetic-codex-token",
    providerSpecificData: { planType: "plus" },
  });
  let upstreamAttempts = 0;
  globalThis.fetch = async () => {
    upstreamAttempts++;
    throw new Error("upstream must not be reached");
  };
  const response = await handleChat(buildRequest({
    url: "http://localhost/v1/responses",
    body: { model: "codex/gpt-5.6-sol", input, stream },
  }));
  const text = await response.text();
  return { response, text, upstreamAttempts };
}

test.beforeEach(async () => resetStorage());
test.after(async () => harness.cleanup());

for (const stream of [false, true]) {
  test(`malformed historical arguments fail locally for stream=${stream}`, async () => {
    const result = await post([
      { type: "function_call", call_id: privateCallId, name: "lookup", arguments: malformedArguments },
      { type: "function_call_output", call_id: privateCallId, output: "ok" },
    ], stream);
    assert.equal(result.response.status, 400);
    assert.equal(result.upstreamAttempts, 0);
    assert.doesNotMatch(result.text, /private_argument|call_private_do_not_echo/);
    assert.match(result.text, /malformed arguments/i);
  });

  test(`orphaned output fails locally for stream=${stream}`, async () => {
    const result = await post([
      { type: "function_call_output", call_id: privateCallId, output: "private output" },
    ], stream);
    assert.equal(result.response.status, 400);
    assert.equal(result.upstreamAttempts, 0);
    assert.doesNotMatch(result.text, /private output|call_private_do_not_echo/);
    assert.match(result.text, /does not match a local tool call/i);
  });
}

test("missing local output fails closed before transport", async () => {
  const result = await post([
    { type: "function_call", call_id: privateCallId, name: "lookup", arguments: "{}" },
  ], false);
  assert.equal(result.response.status, 400);
  assert.equal(result.upstreamAttempts, 0);
  assert.doesNotMatch(result.text, /call_private_do_not_echo/);
  assert.match(result.text, /missing its output/i);
});

test("valid pair and empty-object arguments reach the transport boundary", async () => {
  await seedConnection("codex", {
    apiKey: "synthetic-codex-token",
    providerSpecificData: { planType: "plus" },
  });
  let upstreamAttempts = 0;
  globalThis.fetch = async () => {
    upstreamAttempts++;
    return new Response(JSON.stringify({ id: "resp_ok", object: "response", status: "completed", output: [] }), {
      status: 200,
      headers: { "content-type": "application/json" },
    });
  };
  const response = await handleChat(buildRequest({
    url: "http://localhost/v1/responses",
    body: {
      model: "codex/gpt-5.6-sol",
      input: [
        { type: "function_call", call_id: "call_ok", name: "lookup", arguments: "{}" },
        { type: "function_call_output", call_id: "call_ok", output: "ok" },
      ],
      stream: false,
    },
  }));
  assert.equal(response.status, 200);
  assert.equal(upstreamAttempts, 1);
});
