// Child scenario for connection-recovery-scheduler-stop.test.ts. Not a test file (no .test. infix),
// so the runner does not collect it. Runs as a non-test entry so the production guard
// isRecoverySchedulerDisabled() evaluates honestly to "enabled". Reports ONLY observed values:
//  - liveInterval*: whether the scheduler's own module state holds an interval handle
//  - intervalsCreated*: how many setInterval calls the scheduler made (counted by wrapping the
//    fake setInterval AFTER mock.timers.enable, so the scheduler's global lookup hits the wrapper)
import { mock } from "node:test";
import {
  initConnectionRecoveryScheduler,
  stopConnectionRecoveryScheduler,
} from "../../../src/lib/quota/connectionRecovery.ts";

const scenario = process.argv[2];
const recoveryState = () =>
  (globalThis as unknown as { __omnirouteConnRecovery?: { interval: unknown } })
    .__omnirouteConnRecovery;

mock.timers.enable({ apis: ["setTimeout", "setInterval"] });

let intervalsCreated = 0;
const fakeSetInterval = globalThis.setInterval;
(globalThis as any).setInterval = (...args: any[]) => {
  intervalsCreated += 1;
  return (fakeSetInterval as any)(...args);
};

const result: Record<string, unknown> = {};

if (scenario === "stop-during-startup-delay") {
  initConnectionRecoveryScheduler();
  mock.timers.tick(5_000); // inside the 15 s startup delay
  stopConnectionRecoveryScheduler();
  mock.timers.tick(120_000); // far past the startup delay and several tick periods
  result.intervalsCreatedAfterStop = intervalsCreated;
  result.liveIntervalAfterStop = recoveryState()?.interval != null;
} else if (scenario === "restart-single-schedule") {
  initConnectionRecoveryScheduler();
  stopConnectionRecoveryScheduler(); // stop during the startup delay
  initConnectionRecoveryScheduler(); // re-init
  mock.timers.tick(15_000 + 1_000); // past the startup delay: the startup callback runs once
  result.intervalsCreated = intervalsCreated;
  result.liveIntervalAfterRestart = recoveryState()?.interval != null;
  stopConnectionRecoveryScheduler();
} else if (scenario === "uninterrupted-start") {
  initConnectionRecoveryScheduler();
  mock.timers.tick(15_000 + 1_000); // past the startup delay
  result.intervalsCreated = intervalsCreated;
  result.intervalLiveAfterStartup = recoveryState()?.interval != null;
  stopConnectionRecoveryScheduler();
} else {
  throw new Error(`unknown scenario ${scenario}`);
}

mock.timers.reset();
console.log("SCHEDULER_RESULT " + JSON.stringify(result));
