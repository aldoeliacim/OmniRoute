import assert from "node:assert/strict";
import test from "node:test";
import { buildErrorBody } from "../../open-sse/utils/error.ts";

for (const code of ["invalid_json_payload", "invalid_sse_payload"]) {
  test(`preserves the public malformed-payload classification ${code}`, () => {
    const body = buildErrorBody(502, "Invalid response from provider", undefined, {
      type: code,
      code,
    });

    assert.equal(body.error.code, code);
    assert.equal(body.error.type, code);
  });
}

test("does not expose unknown provider diagnostic identifiers", () => {
  const code = "private_provider_diagnostic";
  const body = buildErrorBody(502, "Invalid response from provider", undefined, {
    type: code,
    code,
  });

  assert.notEqual(body.error.code, code);
  assert.notEqual(body.error.type, code);
});
