import test from "node:test";
import assert from "node:assert/strict";
import { spawnSync } from "node:child_process";
import path from "node:path";
import { fileURLToPath } from "node:url";

// Bug 2 (shutdown race). `initConnectionRecoveryScheduler` kept the 15 s startup delay in a LOCAL
// `timer`; `stopConnectionRecoveryScheduler` only cleared `state.interval`. A stop during the startup
// delay therefore left that timer alive, which later created an interval the stop could never clear,
// and a re-init could stack a second schedule. Fix: the startup timer lives in module state and stop clears it.
//
// `isRecoverySchedulerDisabled()` is true under any automated test process (`--test` / NODE_ENV=test).
// That production guard is deliberately NOT bypassed. The scheduler runs in a child Node process whose
// entry is not a test runner, so the guard evaluates honestly to "enabled". The child uses node:test
// mock timers (fake clock): no real waiting, no network. DATA_DIR is isolated by isolateDataDir.ts.

const REPO_ROOT = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "../../..");
const SCENARIO_MARK = "SCHEDULER_RESULT ";

function runSchedulerScenario(scenario: string): Record<string, unknown> {
  const child = path.join(REPO_ROOT, "tests/unit/quota/_scheduler-scenario.mts");
  const res = spawnSync(
    process.execPath,
    [
      "--import", "tsx/esm",
      "--import", "./open-sse/utils/setupPolyfill.ts",
      "--import", "./tests/_setup/isolateDataDir.ts",
      child,
      scenario,
    ],
    {
      cwd: REPO_ROOT,
      env: {
        PATH: process.env.PATH,
        HOME: process.env.HOME,
        DISABLE_SQLITE_AUTO_BACKUP: "true",
        ESBUILD_BINARY_PATH: process.env.ESBUILD_BINARY_PATH,
      },
      encoding: "utf8",
      timeout: 120_000,
    }
  );
  assert.equal(res.status, 0, `scheduler child exited ${res.status}: ${res.stderr}`);
  const line = (res.stdout || "").split("\n").find((l) => l.startsWith(SCENARIO_MARK));
  assert.ok(line, `child printed no ${SCENARIO_MARK} line: ${(res.stdout || "").slice(-400)}`);
  return JSON.parse(line.slice(SCENARIO_MARK.length)) as Record<string, unknown>;
}

test("RED-2: stop during the startup delay creates no interval even after the delay elapses", () => {
  const r = runSchedulerScenario("stop-during-startup-delay");
  assert.equal(r.intervalsCreatedAfterStop, 0, "no setInterval may run after stop");
  assert.equal(r.liveIntervalAfterStop, false, "stop must cancel the pending startup timer");
});

test("RED-2: start -> stop(during delay) -> start yields exactly one interval", () => {
  const r = runSchedulerScenario("restart-single-schedule");
  assert.equal(r.intervalsCreated, 1, "re-init must schedule exactly one interval, not two");
  assert.equal(r.liveIntervalAfterRestart, true, "the re-init schedule must be live");
});

test("POSITIVE CONTROL: uninterrupted start creates exactly one live interval after the delay", () => {
  const r = runSchedulerScenario("uninterrupted-start");
  assert.equal(r.intervalsCreated, 1, "normal start schedules exactly one interval");
  assert.equal(r.intervalLiveAfterStartup, true, "normal start must schedule the interval");
});
