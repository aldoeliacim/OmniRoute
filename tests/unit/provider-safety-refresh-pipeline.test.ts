import assert from "node:assert/strict";
import test from "node:test";
import {
  runProviderExecutionPipeline,
  type ProviderExecutionPipelineInput,
} from "../../open-sse/handlers/chatCore/providerExecutionPipeline.ts";

// Exercise the real pipeline with a mock upstream, not a replacement decision helper.
for (const stream of [false, true]) {
  for (const enabled of [false, true]) {
    test(`Codex pipeline stream=${stream}, flag=${enabled}: safety refusal owns no auth recovery`, async () => {
      const previous = process.env.PROVIDER_SAFETY_STOPS_TERMINAL;
      if (enabled) process.env.PROVIDER_SAFETY_STOPS_TERMINAL = "true";
      else delete process.env.PROVIDER_SAFETY_STOPS_TERMINAL;
      const body = {
        model: "synthetic-model",
        messages: [{ role: "user", content: "Say hello." }],
      };
      const originalBody = structuredClone(body);
      const refusal = { error: { code: "content_policy_violation", message: "Synthetic refusal" } };
      const response = new Response(JSON.stringify(refusal), { status: 403 });
      const unexpected = () => assert.fail("a refusal must not mutate credential/account health");
      let sends = 0;
      const input: ProviderExecutionPipelineInput = {
        policy: { allowAccountRotation: true, allowModelFallback: true },
        target: {
          provider: "codex",
          requestedModel: body.model,
          sourceFormat: "openai",
          targetFormat: "openai-responses",
          stream,
        },
        connection: {
          initialConnectionId: "synthetic-connection",
          getCurrentConnectionId: () => "synthetic-connection",
          getCredentials: () => ({ accessToken: "synthetic-token" }),
          replaceCredentials: unexpected,
          refreshCredentials: async () => unexpected(),
          onCredentialsRefreshed: unexpected,
          assertManagedLeaseFence: () => {},
          getProviderCredentials: async () => unexpected(),
        },
        wire: {
          body,
          currentModel: body.model,
          triedModels: new Set([body.model]),
          setBodyAndModel: unexpected,
        },
        state: {
          updatePendingStage: () => {},
          recordRateLimitHeaders: () => {},
          recordRateLimitBody: () => {},
          writeTerminalStatus: async () => unexpected(),
          persistConnectionPatch: unexpected,
          setConnectionRateLimitedUntil: unexpected,
          lockModel: unexpected,
          recordAntigravityQuotaState: async () => unexpected(),
          markAccountSemaphoreBlocked: unexpected,
          isolateProbeFailures: () => false,
          onCodexScopeRateLimited: unexpected,
          onClearSessionAffinity: unexpected,
          onAuditAccountRotation: unexpected,
        },
        getNextFamilyFallback: async () => unexpected(),
        sendProviderAttempt: async () => {
          sends += 1;
          return { response, url: "https://synthetic.invalid", headers: {}, transformedBody: body };
        },
      };
      try {
        const outcome = await runProviderExecutionPipeline(input);
        assert.equal(sends, 1);
        assert.equal(outcome.kind, "error");
        if (outcome.kind !== "error") assert.fail("expected refusal outcome");
        assert.equal(outcome.result.status, 403);
        assert.equal(outcome.result.response, response);
        assert.equal(response.bodyUsed, false);
        assert.deepEqual(await response.json(), refusal);
        assert.deepEqual(body, originalBody);
        assert.equal(outcome.connectionId, "synthetic-connection");
      } finally {
        if (previous === undefined) delete process.env.PROVIDER_SAFETY_STOPS_TERMINAL;
        else process.env.PROVIDER_SAFETY_STOPS_TERMINAL = previous;
      }
    });
  }
}
