import test from "node:test";
import assert from "node:assert/strict";
import dns from "node:dns";
import { mock } from "node:test";

process.env.REQUIRE_API_KEY = "false";
process.env.API_KEY_SECRET = "synthetic-test-only";
process.env.OMNIROUTE_CODEX_WS_ENABLED = "false";
process.env.PROVIDER_SAFETY_STOPS_TERMINAL = "true";

const { initTranslators } = await import("../../open-sse/translator/index.ts");
const db = await import("../../src/lib/db/providers.ts");
const { handleChat } = await import("../../src/sse/handlers/chat.ts");
const { setSafeOutboundPinnedFetchTestOverride } =
  await import("../../src/shared/network/safeOutboundFetch.ts");

initTranslators();
const lookup = mock.method(
  dns.promises,
  "lookup",
  async () => [{ address: "8.8.8.8", family: 4 }] as never
);
setSafeOutboundPinnedFetchTestOverride(
  () => async () => Response.json({ name: "@openai/codex", version: "0.199.0" })
);
const originalFetch = globalThis.fetch;

test.after(() => {
  globalThis.fetch = originalFetch;
  lookup.mock.restore();
  setSafeOutboundPinnedFetchTestOverride(undefined);
});

test("nonstream safety 403 with quota-like prose never rotates", async () => {
  const a = await db.createProviderConnection({
    provider: "codex",
    name: "quota-one",
    authType: "oauth",
    accessToken: "synthetic-one",
    isActive: true,
    priority: 1,
    providerSpecificData: { codexFingerprintMode: "off" },
  });
  const b = await db.createProviderConnection({
    provider: "codex",
    name: "quota-two",
    authType: "oauth",
    accessToken: "synthetic-two",
    isActive: true,
    priority: 2,
    providerSpecificData: { codexFingerprintMode: "off" },
  });
  let posts = 0;
  globalThis.fetch = async () => {
    posts++;
    return Response.json(
      {
        error: {
          message: "insufficient credits",
          type: "invalid_request_error",
          code: "misalignment_policy_violation",
        },
      },
      { status: 403 }
    );
  };
  try {
    const body = {
      model: "codex/gpt-5.5",
      stream: false,
      input: [
        { type: "message", role: "user", content: [{ type: "input_text", text: "synthetic" }] },
      ],
    };
    const response = await handleChat(
      new Request("http://localhost/v1/responses", {
        method: "POST",
        headers: { "content-type": "application/json" },
        body: JSON.stringify(body),
      })
    );
    const text = await response.text();
    assert.equal(posts, 1);
    assert.equal(response.status, 403);
    assert.ok(text.includes("misalignment_policy_violation"));
    assert.equal((await db.getProviderConnectionById(a.id))?.isActive, true);
    assert.equal((await db.getProviderConnectionById(b.id))?.isActive, true);
  } finally {
    await db.updateProviderConnection(a.id, { isActive: false });
    await db.updateProviderConnection(b.id, { isActive: false });
  }
});

for (const streaming of [false, true])
  test(`over-cap 403 ${streaming ? "stream" : "nonstream"} cannot authorize account rotation or corrupt health`, async () => {
    const a = await db.createProviderConnection({
      provider: "codex",
      name: "cap-one",
      authType: "oauth",
      accessToken: "synthetic-one",
      isActive: true,
      priority: 1,
      providerSpecificData: { codexFingerprintMode: "off" },
    });
    const b = await db.createProviderConnection({
      provider: "codex",
      name: "cap-two",
      authType: "oauth",
      accessToken: "synthetic-two",
      isActive: true,
      priority: 2,
      providerSpecificData: { codexFingerprintMode: "off" },
    });
    let posts = 0;
    let pulls = 0;
    globalThis.fetch = async () => {
      posts++;
      return new Response(
        new ReadableStream(
          {
            pull(controller) {
              pulls++;
              controller.enqueue(new Uint8Array([120]));
              controller.close();
            },
          },
          { highWaterMark: 0 }
        ),
        { status: 403, headers: { "content-length": "999999999" } }
      );
    };
    try {
      const body = {
        model: "codex/gpt-5.5",
        stream: streaming,
        input: [
          { type: "message", role: "user", content: [{ type: "input_text", text: "synthetic" }] },
        ],
      };
      const response = await handleChat(
        new Request("http://localhost/v1/responses", {
          method: "POST",
          headers: { "content-type": "application/json" },
          body: JSON.stringify(body),
        })
      );
      await response.text();
      assert.equal(posts, 1, "one upstream dispatch only");
      assert.equal(pulls, 0, "declared over-cap body must not be pulled");
      assert.equal((await db.getProviderConnectionById(a.id))?.isActive, true);
      assert.equal((await db.getProviderConnectionById(b.id))?.isActive, true);
    } finally {
      await db.updateProviderConnection(a.id, { isActive: false });
      await db.updateProviderConnection(b.id, { isActive: false });
    }
  });

for (const stream of [false, true]) {
  for (const endpoint of ["responses", "chat/completions"]) {
    test(`stalled unknown-length 403 ${endpoint} ${stream ? "stream" : "json"} terminates without replay`, async () => {
      const a = await db.createProviderConnection({
        provider: "codex",
        name: "stall-one",
        authType: "oauth",
        accessToken: "synthetic-one",
        isActive: true,
        priority: 1,
        providerSpecificData: { codexFingerprintMode: "off" },
      });
      const b = await db.createProviderConnection({
        provider: "codex",
        name: "stall-two",
        authType: "oauth",
        accessToken: "synthetic-two",
        isActive: true,
        priority: 2,
        providerSpecificData: { codexFingerprintMode: "off" },
      });
      let posts = 0;
      let cancels = 0;
      let controller: ReadableStreamDefaultController<Uint8Array> | undefined;
      globalThis.fetch = async () => {
        posts++;
        return new Response(
          new ReadableStream<Uint8Array>(
            {
              start(c) {
                controller = c;
              },
              cancel() {
                cancels++;
              },
            },
            { highWaterMark: 0 }
          ),
          { status: 403 }
        );
      };
      const body =
        endpoint === "responses"
          ? {
              model: "codex/gpt-5.5",
              stream,
              input: [
                {
                  type: "message",
                  role: "user",
                  content: [{ type: "input_text", text: "synthetic" }],
                },
              ],
            }
          : { model: "codex/gpt-5.5", stream, messages: [{ role: "user", content: "synthetic" }] };
      const pending = handleChat(
        new Request(`http://localhost/v1/${endpoint}`, {
          method: "POST",
          headers: { "content-type": "application/json" },
          body: JSON.stringify(body),
        })
      );
      let timer: ReturnType<typeof setTimeout> | undefined;
      try {
        const timeout = new Promise<null>((resolve) => {
          timer = setTimeout(() => resolve(null), 6500);
        });
        const response = await Promise.race([pending, timeout]);
        assert.notEqual(response, null, "inspection must finish within bounded deadline");
        assert.equal(posts, 1, "one upstream dispatch only");
        assert.equal(cancels, 1, "source cancelled exactly once");
        assert.equal(response!.status, 403);
        const text = await response!.text();
        assert.ok(
          !text.includes("misalignment_policy_violation"),
          "indeterminate is not a confirmed safety refusal"
        );
        assert.equal((await db.getProviderConnectionById(a.id))?.isActive, true);
        assert.equal((await db.getProviderConnectionById(b.id))?.isActive, true);
      } finally {
        clearTimeout(timer);
        if (cancels === 0 && controller) controller.close();
        await db.updateProviderConnection(a.id, { isActive: false });
        await db.updateProviderConnection(b.id, { isActive: false });
      }
    });
  }
}

for (const stream of [false, true]) {
  for (const endpoint of ["responses", "chat/completions"]) {
    for (const shape of ["root", "nested"]) {
      for (const code of ["misalignment_policy_violation", "content_policy_violation"]) {
        test(`synthetic ${endpoint} ${stream ? "stream" : "json"} ${shape} ${code} stops before another account`, async () => {
          const a = await db.createProviderConnection({
            provider: "codex",
            name: "one",
            authType: "oauth",
            accessToken: "synthetic-one",
            isActive: true,
            priority: 1,
            providerSpecificData: { codexFingerprintMode: "off" },
          });
          const b = await db.createProviderConnection({
            provider: "codex",
            name: "two",
            authType: "oauth",
            accessToken: "synthetic-two",
            isActive: true,
            priority: 2,
            providerSpecificData: { codexFingerprintMode: "off" },
          });
          let posts = 0;
          globalThis.fetch = async (input) => {
            if (new URL(String(input)).hostname !== "chatgpt.com")
              throw new Error("unexpected host");
            posts++;
            const error = { message: "synthetic stop", type: "invalid_request_error", code };
            return Response.json(shape === "root" ? { error } : { response: { error } }, {
              status: 403,
            });
          };
          try {
            const body =
              endpoint === "responses"
                ? {
                    model: "codex/gpt-5.5",
                    stream,
                    input: [
                      {
                        type: "message",
                        role: "user",
                        content: [{ type: "input_text", text: "synthetic" }],
                      },
                    ],
                  }
                : {
                    model: "codex/gpt-5.5",
                    stream,
                    messages: [{ role: "user", content: "synthetic" }],
                  };
            const response = await handleChat(
              new Request(`http://localhost/v1/${endpoint}`, {
                method: "POST",
                headers: { "content-type": "application/json" },
                body: JSON.stringify(body),
              })
            );
            const text = await response.text();
            const first = await db.getProviderConnectionById(a.id);
            const second = await db.getProviderConnectionById(b.id);
            assert.equal(posts, 1, "one upstream dispatch only");
            assert.equal(response.status, 403);
            assert.ok(text.includes(code), "safety identifier preserved");
            assert.equal(first?.isActive, true);
            assert.equal(second?.isActive, true);
            assert.notEqual(first?.testStatus, "banned");
          } finally {
            await db.updateProviderConnection(a.id, { isActive: false });
            await db.updateProviderConnection(b.id, { isActive: false });
          }
        });
      }
    }
  }
}
