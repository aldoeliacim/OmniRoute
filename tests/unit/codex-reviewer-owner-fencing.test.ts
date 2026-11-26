import test from "node:test";
import assert from "node:assert/strict";
import {
  refreshCodexClientVersion,
  resolveCodexClientVersion,
  clearCodexClientVersionCache,
  resetCodexClientVersionCacheForTests,
  getCodexVersionObservation,
} from "../../open-sse/config/codexClient.ts";
import { prepareCodexInferenceVersion } from "../../open-sse/config/codexClientServer.ts";
const reset = () => {
  clearCodexClientVersionCache();
  resetCodexClientVersionCacheForTests();
};
const registry = (v: string) => Response.json({ name: "@openai/codex", version: v });
const release = (v: string) =>
  Response.json({ tag_name: "rust-v" + v, prerelease: false, draft: false });
test("shared background github owner must not publish after fallback owner expires", async () => {
  reset();
  const orig = globalThis.fetch;
  const oldNow = Date.now;
  let now = oldNow();
  Date.now = () => now;
  const late = Promise.withResolvers<Response>();
  let calls = 0;
  try {
    globalThis.fetch = (async () => {
      calls++;
      return late.promise;
    }) as typeof fetch;
    const background = resolveCodexClientVersion();
    const t = performance.now();
    const pending = refreshCodexClientVersion(async () => new Response(null, { status: 503 }));
    await pending;
    const elapsed = performance.now() - t;
    assert.ok(elapsed >= 4800 && elapsed < 5800, `elapsed ${elapsed}`);
    resetCodexClientVersionCacheForTests();
    await refreshCodexClientVersion(async () => registry("0.202.0"));
    now += 60_000;
    late.resolve(release("0.199.0"));
    await background;
    const obs = getCodexVersionObservation();
    console.log("late-existing-owner", JSON.stringify({ elapsed, calls, obs }));
    now += 6 * 60 * 60 * 1000 - 30_000;
    const value = await refreshCodexClientVersion(async () => new Response(null, { status: 503 }));
    console.log("expired registry selection", value, getCodexVersionObservation());
    assert.equal(
      value,
      "0.202.0",
      "late stale GitHub replaced newer registry when registry expired"
    );
  } finally {
    late.resolve(release("0.199.0"));
    globalThis.fetch = orig;
    Date.now = oldNow;
    reset();
  }
});
test("npm stall shares five-second deadline", async () => {
  reset();
  let gh = 0;
  const old = globalThis.fetch;
  try {
    globalThis.fetch = (async () => {
      gh++;
      return release("0.199.0");
    }) as typeof fetch;
    const start = performance.now();
    await refreshCodexClientVersion(async () => new Promise<Response>(() => {}));
    const ms = performance.now() - start;
    console.log("stall elapsed", ms, "github calls", gh);
    assert.ok(ms >= 4800 && ms < 5800);
    assert.equal(gh, 0);
  } finally {
    globalThis.fetch = old;
    reset();
  }
});
test("malformed and prerelease fallback ignored", async () => {
  for (const payload of [
    { tag_name: "rust-v0.199.0-rc.1", draft: false, prerelease: false },
    { tag_name: "rust-v0.199.0", draft: false, prerelease: true },
  ]) {
    reset();
    const old = globalThis.fetch;
    try {
      globalThis.fetch = (async () => Response.json(payload)) as typeof fetch;
      await refreshCodexClientVersion(async () => new Response(null, { status: 503 }));
      assert.equal(getCodexVersionObservation().source, "default");
    } finally {
      globalThis.fetch = old;
      reset();
    }
  }
});

test("one caller abort does not cancel shared fallback, delayed headers and body", async () => {
  reset();
  const old = globalThis.fetch;
  const headers = Promise.withResolvers<Response>(),
    body = Promise.withResolvers<void>();
  let gh = 0,
    npm = 0,
    unhandled = 0;
  const onUnhandled = () => unhandled++;
  process.on("unhandledRejection", onUnhandled);
  try {
    globalThis.fetch = (async () => {
      gh++;
      return headers.promise;
    }) as typeof fetch;
    const pending = refreshCodexClientVersion(async () => {
      npm++;
      return new Response(null, { status: 503 });
    });
    const ac = new AbortController();
    const a = prepareCodexInferenceVersion(ac.signal);
    const b = prepareCodexInferenceVersion();
    ac.abort(new Error("synthetic abort"));
    await assert.rejects(a, /synthetic abort/);
    assert.equal(gh, 1);
    assert.equal(npm, 1);
    const stream = new ReadableStream({
      async start(controller) {
        await body.promise;
        controller.enqueue(
          new TextEncoder().encode(
            JSON.stringify({ tag_name: "rust-v0.199.0", draft: false, prerelease: false })
          )
        );
        controller.close();
      },
    });
    headers.resolve(new Response(stream));
    await new Promise((r) => setTimeout(r, 25));
    assert.equal(getCodexVersionObservation().source, "default");
    body.resolve();
    await Promise.all([pending, b]);
    await new Promise((r) => setTimeout(r, 0));
    assert.equal(getCodexVersionObservation().version, "0.199.0");
    assert.equal(unhandled, 0);
    console.log("waiters npm", npm, "github", gh, "unhandled", unhandled);
  } finally {
    headers.resolve(release("0.199.0"));
    body.resolve();
    globalThis.fetch = old;
    process.removeListener("unhandledRejection", onUnhandled);
    reset();
  }
});
test("nonsettling cancel is not awaited on rejected fallback", async () => {
  reset();
  const old = globalThis.fetch;
  let cancelled = 0;
  try {
    globalThis.fetch = (async () =>
      new Response(
        new ReadableStream({
          cancel() {
            cancelled++;
            return new Promise<void>(() => {});
          },
        }),
        { status: 503 }
      )) as typeof fetch;
    const t = performance.now();
    await refreshCodexClientVersion(async () => new Response(null, { status: 503 }));
    const ms = performance.now() - t;
    console.log("nonsettling cancel ms", ms, "cancel calls", cancelled);
    assert.ok(ms < 1000);
    assert.equal(cancelled, 1);
  } finally {
    globalThis.fetch = old;
    reset();
  }
});
