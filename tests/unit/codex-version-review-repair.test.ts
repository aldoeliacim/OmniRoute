import test from "node:test";
import assert from "node:assert/strict";
import {
  clearCodexClientVersionCache,
  resetCodexClientVersionCacheForTests,
  refreshCodexClientVersion,
  resolveCodexClientVersion,
  CODEX_VERSION_CACHE_TTL_MS,
  getCodexClientVersion,
  getCodexVersionObservation,
} from "../../open-sse/config/codexClient.ts";

test("registry rollback replaces historical success", async () => {
  clearCodexClientVersionCache();
  resetCodexClientVersionCacheForTests();
  const old = Date.now;
  let now = 1_000_000_000;
  Date.now = () => now;
  try {
    assert.equal(
      await refreshCodexClientVersion(async () =>
        Response.json({ name: "@openai/codex", version: "900.0.0" })
      ),
      "900.0.0"
    );
    now += CODEX_VERSION_CACHE_TTL_MS + 1;
    assert.equal(
      await refreshCodexClientVersion(async () =>
        Response.json({ name: "@openai/codex", version: "0.172.0" })
      ),
      "0.172.0"
    );
  } finally {
    Date.now = old;
    clearCodexClientVersionCache();
    resetCodexClientVersionCacheForTests();
  }
});

test("new registry observation supersedes an older github observation", async () => {
  clearCodexClientVersionCache();
  resetCodexClientVersionCacheForTests();
  const old = Date.now;
  let now = 1_000_000_000;
  Date.now = () => now;
  try {
    assert.equal(
      await resolveCodexClientVersion(async () =>
        Response.json({
          tag_name: "rust-v900.0.0",
          prerelease: false,
          draft: false,
        })
      ),
      "900.0.0"
    );
    now += CODEX_VERSION_CACHE_TTL_MS + 1;
    assert.equal(
      await refreshCodexClientVersion(async () =>
        Response.json({
          name: "@openai/codex",
          version: "0.172.0",
        })
      ),
      "0.172.0"
    );
  } finally {
    Date.now = old;
    clearCodexClientVersionCache();
    resetCodexClientVersionCacheForTests();
  }
});

test("github rollback replaces its prior observation", async () => {
  clearCodexClientVersionCache();
  resetCodexClientVersionCacheForTests();
  const old = Date.now;
  let now = 1_000_000_000;
  Date.now = () => now;
  try {
    await resolveCodexClientVersion(async () =>
      Response.json({
        tag_name: "rust-v900.0.0",
        prerelease: false,
        draft: false,
      })
    );
    now += CODEX_VERSION_CACHE_TTL_MS + 1;
    assert.equal(
      await resolveCodexClientVersion(async () =>
        Response.json({
          tag_name: "rust-v0.172.0",
          prerelease: false,
          draft: false,
        })
      ),
      "0.172.0"
    );
  } finally {
    Date.now = old;
    clearCodexClientVersionCache();
    resetCodexClientVersionCacheForTests();
  }
});

test("fresh registry authority defeats a newly fetched lagging GitHub release", async () => {
  clearCodexClientVersionCache();
  resetCodexClientVersionCacheForTests();
  try {
    await refreshCodexClientVersion(async () =>
      Response.json({ name: "@openai/codex", version: "0.172.0" })
    );
    await resolveCodexClientVersion(async () =>
      Response.json({ tag_name: "rust-v900.0.0", prerelease: false, draft: false })
    );
    assert.equal(getCodexClientVersion(), "0.172.0");
  } finally {
    clearCodexClientVersionCache();
    resetCodexClientVersionCacheForTests();
  }
});

test("reset fences an old registry owner even before it completes", async () => {
  resetCodexClientVersionCacheForTests();
  const gate = Promise.withResolvers<Response>();
  const old = refreshCodexClientVersion(() => gate.promise);
  resetCodexClientVersionCacheForTests();
  await refreshCodexClientVersion(async () =>
    Response.json({ name: "@openai/codex", version: "0.172.0" })
  );
  gate.resolve(Response.json({ name: "@openai/codex", version: "900.0.0" }));
  await old;
  assert.equal(getCodexClientVersion(), "0.172.0");
  resetCodexClientVersionCacheForTests();
});

test("whole attempt deadline rejects a late always-ready response body", async () => {
  clearCodexClientVersionCache();
  resetCodexClientVersionCacheForTests();
  const now = performance.now.bind(performance);
  let ticks = 0;
  test.mock.method(performance, "now", () => (ticks++ === 0 ? now() : now() + 6_000));
  try {
    const result = await refreshCodexClientVersion(async () =>
      Response.json({ name: "@openai/codex", version: "900.0.0" })
    );
    assert.notEqual(result, "900.0.0");
  } finally {
    test.mock.restoreAll();
    resetCodexClientVersionCacheForTests();
  }
});

test("observation reports disagreement, github fallback and stale last-known state", async () => {
  clearCodexClientVersionCache();
  resetCodexClientVersionCacheForTests();
  const old = Date.now;
  let now = 1_000_000_000;
  Date.now = () => now;
  try {
    await resolveCodexClientVersion(async () =>
      Response.json({ tag_name: "rust-v900.0.0", prerelease: false, draft: false })
    );
    await refreshCodexClientVersion(async () =>
      Response.json({ name: "@openai/codex", version: "0.172.0" })
    );
    assert.deepEqual(getCodexVersionObservation(), {
      version: "0.172.0",
      source: "registry",
      stale: false,
      disagreement: true,
    });
    now += CODEX_VERSION_CACHE_TTL_MS + 1;
    await resolveCodexClientVersion(async () =>
      Response.json({ tag_name: "rust-v0.173.0", prerelease: false, draft: false })
    );
    assert.deepEqual(getCodexVersionObservation(), {
      version: "0.173.0",
      source: "github",
      stale: false,
      disagreement: false,
    });
    now += CODEX_VERSION_CACHE_TTL_MS + 1;
    await resolveCodexClientVersion(async () => {
      throw new Error("offline");
    });
    await refreshCodexClientVersion(async () => {
      throw new Error("offline");
    });
    assert.deepEqual(getCodexVersionObservation(), {
      version: "0.173.0",
      source: "github",
      stale: true,
      disagreement: false,
    });
  } finally {
    Date.now = old;
    clearCodexClientVersionCache();
    resetCodexClientVersionCacheForTests();
  }
});

test("late registry headers after timeout are cancelled without changing recovered version", async () => {
  clearCodexClientVersionCache();
  resetCodexClientVersionCacheForTests();
  const controller = new AbortController();
  test.mock.method(AbortSignal, "timeout", () => controller.signal);
  const gate = Promise.withResolvers<Response>();
  let cancelled = false;
  try {
    const pending = refreshCodexClientVersion(() => gate.promise);
    controller.abort();
    await pending;
    test.mock.restoreAll();
    resetCodexClientVersionCacheForTests();
    await refreshCodexClientVersion(async () =>
      Response.json({ name: "@openai/codex", version: "0.172.0" })
    );
    gate.resolve(
      new Response(
        new ReadableStream({
          cancel() {
            cancelled = true;
            return new Promise<void>(() => {});
          },
        })
      )
    );
    await new Promise((resolve) => setImmediate(resolve));
    assert.equal(cancelled, true);
    assert.equal(getCodexClientVersion(), "0.172.0");
  } finally {
    test.mock.restoreAll();
    resetCodexClientVersionCacheForTests();
  }
});

test("github refusal cancellation cannot hold refresh", async () => {
  clearCodexClientVersionCache();
  try {
    const result = resolveCodexClientVersion(
      async () =>
        new Response(
          new ReadableStream({
            cancel() {
              return new Promise<void>(() => {});
            },
          }),
          { status: 503 }
        )
    );
    assert.notEqual(
      await Promise.race([
        result.then(() => "done"),
        new Promise<string>((r) => setTimeout(() => r("pending"), 100)),
      ]),
      "pending"
    );
  } finally {
    clearCodexClientVersionCache();
  }
});

test("stalled registry retires shared owner and allows healthy retry", async () => {
  clearCodexClientVersionCache();
  resetCodexClientVersionCacheForTests();
  let complete!: (response: Response) => void;
  const stalled = refreshCodexClientVersion(
    () =>
      new Promise<Response>((resolve) => {
        complete = resolve;
      })
  );
  const result = await Promise.race([
    stalled.then(() => "resolved"),
    new Promise<string>((resolve) => setTimeout(() => resolve("pending"), 6000)),
  ]);
  assert.equal(result, "resolved");
  const oldNow = Date.now;
  Date.now = () => oldNow() + 5 * 60 * 1000 + 1;
  const healthy = await refreshCodexClientVersion(async () =>
    Response.json({ name: "@openai/codex", version: "0.172.0" })
  );
  assert.equal(healthy, "0.172.0");
  complete(Response.json({ name: "@openai/codex", version: "900.0.0" }));
  await new Promise((resolve) => setImmediate(resolve));
  assert.equal(
    await refreshCodexClientVersion(async () => {
      throw new Error("unexpected");
    }),
    "0.172.0"
  );
  Date.now = oldNow;
  clearCodexClientVersionCache();
  resetCodexClientVersionCacheForTests();
});
