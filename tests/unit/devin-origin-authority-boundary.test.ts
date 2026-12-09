import assert from "node:assert/strict";
import test from "node:test";

const policy = await import("../../open-sse/utils/localDevinSpawnFailure.ts");

test("local spawn origin cannot be minted or modified through the policy module or global registry", () => {
  assert.equal("localDevinSpawnFailure" in policy, false, "policy exports a response mint");
  assert.equal(
    Reflect.has(globalThis, Symbol.for("omniroute.localDevinSpawnFailure.v1")),
    false,
    "the global registry exposes mutable origin authority"
  );
});
