import assert from "node:assert/strict";
import test from "node:test";
import { build } from "esbuild";

test("the live Codex provider catalog bundles for browsers without server transport", async () => {
  const result = await build({
    entryPoints: ["open-sse/config/codexClient.ts"],
    bundle: true,
    platform: "browser",
    write: false,
    metafile: true,
    logLevel: "silent",
    tsconfig: "tsconfig.json",
  });
  const inputs = Object.keys(result.metafile!.inputs);
  assert.ok(inputs.some((name) => name.endsWith("open-sse/config/codexClient.ts")));
  assert.ok(
    !inputs.some((name) => name.includes("safeOutboundFetch") || name.includes("codexClientServer"))
  );
});
