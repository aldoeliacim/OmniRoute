import assert from "node:assert/strict";
import test from "node:test";
import { isMuseSubscriptionEntitlementError } from "../../open-sse/utils/museSubscriptionEntitlement.ts";
import { extractJsonErrorFields } from "../../open-sse/utils/tencentEnvelope.ts";

const message = "Muse Code subscriptions cover requests from the Muse Code client only.";
const oldFlag = process.env.PROVIDER_SAFETY_STOPS_TERMINAL;
process.env.PROVIDER_SAFETY_STOPS_TERMINAL = "true";
test.after(() => {
  if (oldFlag === undefined) delete process.env.PROVIDER_SAFETY_STOPS_TERMINAL;
  else process.env.PROVIDER_SAFETY_STOPS_TERMINAL = oldFlag;
});

for (const code of [
  "cyber_policy",
  "content_policy_violation",
  "misalignment_policy_violation",
  "account_deactivated",
  "invalid_api_key",
]) {
  for (const [name, body] of [
    ["parent", { code, error: { code: "", type: "permission_error", message } }],
    [
      "Tencent",
      {
        error: { code: "", type: "permission_error", message },
        data: { Response: { Error: { Code: code, Message: message } } },
      },
    ],
    ["Responses", { error: {}, response: { error: { code, type: "permission_error", message } } }],
  ] as const) {
    test(`canonical ${name} ${code} identity is never projected`, () => {
      assert.equal(extractJsonErrorFields(body).errorCode, code);
      assert.equal(isMuseSubscriptionEntitlementError("muse-code", 403, body), false);
    });
  }
}
for (const type of ["authentication_error", "invalid_request_error", "future_denial"]) {
  test(`canonical parent type ${type} is never projected`, () => {
    const body = { type, error: { code: "", type: "", message } };
    assert.equal(extractJsonErrorFields(body).errorType, type);
    assert.equal(isMuseSubscriptionEntitlementError("muse-code", 403, body), false);
  });
}
test("canonical empty nested fields use ordinary parent entitlement", () => {
  const body = {
    message,
    code: "client_attestation_denied",
    type: "permission_error",
    error: { code: "", type: "", message: "" },
  };
  assert.equal(isMuseSubscriptionEntitlementError("muse-code", 403, body), true);
});
