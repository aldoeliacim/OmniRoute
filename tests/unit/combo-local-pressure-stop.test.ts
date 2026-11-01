import assert from "node:assert/strict";
import fs from "node:fs";
import os from "node:os";
import path from "node:path";
import test from "node:test";

const dataDir = fs.mkdtempSync(path.join(os.tmpdir(), "omniroute-local-pressure-stop-"));
process.env.DATA_DIR = dataDir;
process.env.API_KEY_SECRET = "local-pressure-stop-test-only";
process.env.DISABLE_SQLITE_AUTO_BACKUP = "true";

const { handleComboChat } = await import("../../open-sse/services/combo.ts");
const { resetDbInstance } = await import("../../src/lib/db/core.ts");
const noop = () => {};
const log = { info: noop, warn: noop, debug: noop, error: noop };

function pressureResponse(code: string): Response {
  return new Response(
    JSON.stringify({ error: { code, type: "server_error", message: "Local memory pressure" } }),
    { status: 503, headers: { "Content-Type": "application/json", "Retry-After": "5" } }
  );
}

for (const strategy of ["priority", "round-robin"]) {
  for (const code of ["resource_pressure", "heap_pressure"]) {
    test(`${strategy}: ${code} stops the request, not merely provider health accounting`, async () => {
      const calls: string[] = [];
      const first = pressureResponse(code);
      const response = await handleComboChat({
        body: { model: "pressure-test", messages: [{ role: "user", content: "hi" }] },
        combo: {
          name: `local-pressure-${strategy}-${code}`,
          strategy,
          models: [{ model: "codex/gpt-5.2" }, { model: "antigravity/gemini-3-flash" }],
          config: { maxRetries: 1, retryDelayMs: 0 },
        },
        handleSingleModel: async (_body, model) => {
          calls.push(model);
          return first.clone();
        },
        log,
        settings: {},
        allCombos: [],
      });
      assert.equal(
        calls.length,
        1,
        "No per-target retry or alternate model can repair local pressure"
      );
      assert.equal(response.status, 503);
      assert.equal(response.headers.get("retry-after"), "5");
      assert.equal((await response.json()).error.code, code);
    });
  }

  test(`${strategy}: genuine upstream 503 still falls back`, async () => {
    let calls = 0;
    const response = await handleComboChat({
      body: { model: "pressure-control", messages: [{ role: "user", content: "hi" }] },
      combo: {
        name: `upstream-503-control-${strategy}`,
        strategy,
        models: [{ model: "codex/gpt-5.2" }, { model: "antigravity/gemini-3-flash" }],
        config: { maxRetries: 0, retryDelayMs: 0 },
      },
      handleSingleModel: async () => {
        calls += 1;
        if (calls === 1) return pressureResponse("upstream_unavailable");
        return new Response(
          JSON.stringify({
            choices: [{ message: { role: "assistant", content: "OK" }, finish_reason: "stop" }],
          }),
          { headers: { "Content-Type": "application/json" } }
        );
      },
      log,
      settings: {},
      allCombos: [],
    });
    assert.equal(calls, 2);
    assert.equal(response.status, 200);
  });
}

for (const code of ["resource_pressure", "heap_pressure"]) {
  test(`nested execute mode preserves ${code} instead of retrying children or siblings`, async () => {
    const child = {
      name: `pressure-child-${code}`,
      strategy: "priority",
      models: [{ model: "codex/gpt-5.2" }],
      config: { maxRetries: 0 },
    };
    const outer = {
      name: `pressure-parent-${code}`,
      strategy: "priority",
      models: [
        { kind: "combo-ref", comboName: child.name },
        { model: "antigravity/gemini-3-flash" },
      ],
      config: { nestedComboMode: "execute", maxRetries: 2, retryDelayMs: 0 },
    };
    let calls = 0;
    const response = await handleComboChat({
      body: { messages: [{ role: "user", content: "hi" }] },
      combo: outer,
      allCombos: [child, outer],
      handleSingleModel: async () => {
        calls += 1;
        return pressureResponse(code);
      },
      log,
      settings: {},
    });
    assert.equal(calls, 1);
    assert.equal(response.status, 503);
    assert.equal(response.headers.get("retry-after"), "5");
    assert.equal((await response.json()).error.code, code);
  });
}

test("a pressure-rejected hedge aborts its already-running sibling", async () => {
  const calls: string[] = [];
  let firstAborted = false;
  let releaseFirst: (response: Response) => void = () => {};
  const held = new Promise<Response>((resolve) => {
    releaseFirst = resolve;
  });
  try {
    const response = await handleComboChat({
      body: { messages: [{ role: "user", content: "hi" }] },
      combo: {
        name: "pressure-hedge-cancellation",
        strategy: "priority",
        models: ["codex/gpt-5.2", "antigravity/gemini-3-flash", "claude/claude-sonnet-4-6"],
        config: {
          maxRetries: 0,
          zeroLatencyOptimizationsEnabled: true,
          hedging: true,
          hedgeDelayMs: 1,
        },
      },
      handleSingleModel: async (_body, model, target) => {
        calls.push(model);
        if (calls.length === 1) {
          assert.ok(target?.modelAbortSignal);
          target.modelAbortSignal.addEventListener(
            "abort",
            () => {
              firstAborted = true;
              releaseFirst(new Response("Cancelled", { status: 499 }));
            },
            { once: true }
          );
          return held;
        }
        return pressureResponse("resource_pressure");
      },
      log,
      settings: {},
      allCombos: [],
    });
    assert.equal(response.status, 503);
    assert.equal((await response.json()).error.code, "resource_pressure");
    assert.equal(calls.length, 2, "No further hedge may start after the pressure verdict");
    assert.equal(
      firstAborted,
      true,
      "Returning 503 must not leave the other request consuming resources"
    );
  } finally {
    releaseFirst(new Response("Cancelled", { status: 499 }));
    await held;
    await new Promise<void>((resolve) => setImmediate(resolve));
  }
});

test.after(() => {
  resetDbInstance();
  fs.rmSync(dataDir, { recursive: true, force: true });
});
