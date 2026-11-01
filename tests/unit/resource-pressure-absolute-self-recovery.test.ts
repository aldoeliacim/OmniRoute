import assert from "node:assert/strict";
import test from "node:test";
import { createResourcePressureRuntime } from "../../open-sse/utils/resourcePressure.ts";
import type { ResourceSignals } from "../../open-sse/utils/resourcePressurePolicy.ts";

const MiB = 1024 ** 2;

test("absolute heap shedding remains critical to the background self-recovery circuit", async () => {
  let now = 0;
  let heap = 201;
  let scheduled: (() => void) | null = null;
  const exits: number[] = [];
  const runtime = createResourcePressureRuntime({
    heapThresholdMb: 200,
    immediateHeapUsedMb: () => heap,
    nowMs: () => now,
    staleAfterMs: 0,
    schedule: (fn) => {
      scheduled = fn;
    },
    thresholds: { sustainedSamplesCritical: 1 },
    sample: async (): Promise<ResourceSignals> => ({
      observedAtMs: now,
      v8: { heapUsedBytes: heap * MiB, heapLimitBytes: 1_000 * MiB },
      process: {
        rssBytes: 300 * MiB,
        externalBytes: 0,
        arrayBuffersBytes: 0,
        availableBytes: null,
        constrainedBytes: null,
      },
      cgroup: {
        currentBytes: null,
        maxBytes: null,
        highBytes: null,
        fileBytes: null,
        events: null,
      },
      psi: null,
    }),
    selfRestart: {
      enabled: true,
      afterMs: 1_000,
      exitFn: (code) => {
        exits.push(code);
      },
    },
  });
  async function tick(at: number) {
    now = at;
    runtime.check();
    assert.ok(scheduled);
    const refresh = scheduled;
    scheduled = null;
    refresh();
    await runtime.whenRefreshSettled();
  }
  try {
    await tick(0);
    assert.equal(
      runtime.getObservation().state.severity,
      "critical",
      "Sampler must not erase the immediate guard's absolute heap breach merely because the V8 ratio is low"
    );
    assert.equal(runtime.getObservation().state.reason, "v8_heap_absolute");
    await tick(1_001);
    assert.deepEqual(
      exits,
      [1],
      "Sustained admission rejection must reach the native supervisor recovery circuit"
    );
    heap = 100;
    await tick(2_000);
    assert.equal(runtime.getObservation().state.severity, "normal");
    assert.deepEqual(exits, [1]);
  } finally {
    runtime.dispose();
  }
});
