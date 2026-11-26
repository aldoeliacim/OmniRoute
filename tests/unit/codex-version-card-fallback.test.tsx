// @vitest-environment jsdom
import React, { act } from "react";
import { createRoot } from "react-dom/client";
import { afterEach, expect, test, vi } from "vitest";
import ProviderCliVersionSection from "@/app/(dashboard)/dashboard/providers/[id]/components/ProviderCliVersionSection";

const stable = vi.hoisted(() => {
  const translator = Object.assign(
    () => {
      throw new Error("missing");
    },
    { has: () => false }
  );
  return { translator, notify: { error() {} } };
});
vi.mock("next-intl", () => ({ useTranslations: () => stable.translator }));
vi.mock("@/store/notificationStore", () => ({ useNotificationStore: () => stable.notify }));

test("the mounted Codex card fallback explains gateway precedence without a translator", async () => {
  (
    globalThis as typeof globalThis & { IS_REACT_ACT_ENVIRONMENT?: boolean }
  ).IS_REACT_ACT_ENVIRONMENT = true;
  vi.stubGlobal(
    "fetch",
    vi.fn(async () =>
      Response.json({
        items: [
          {
            key: "codex",
            version: null,
            effective: "0.172.0",
            source: "discovered",
            pinned: "0.165.0",
          },
        ],
      })
    )
  );
  const container = document.createElement("div");
  document.body.appendChild(container);
  const root = createRoot(container);
  try {
    await act(async () => {
      root.render(<ProviderCliVersionSection providerId="codex" />);
    });
    await act(async () => {
      await new Promise((resolve) => setTimeout(resolve, 0));
    });
    expect(container.textContent).toContain("Caller-reported versions do not override the gateway");
    expect(container.textContent).toContain(
      "the dashboard override takes precedence over CODEX_CLIENT_VERSION"
    );
  } finally {
    act(() => root.unmount());
    container.remove();
  }
});
afterEach(() => vi.unstubAllGlobals());
