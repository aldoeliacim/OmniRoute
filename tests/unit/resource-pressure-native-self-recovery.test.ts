import assert from "node:assert/strict";
import { spawnSync } from "node:child_process";
import { mkdtempSync, rmSync } from "node:fs";
import { tmpdir } from "node:os";
import path from "node:path";
import test from "node:test";
import { pathToFileURL } from "node:url";

test("absolute heap pressure terminates a real child with native exit 1, not a timeout or signal", () => {
  const home = mkdtempSync(path.join(tmpdir(), "omniroute-native-recovery-"));
  const moduleUrl = pathToFileURL(
    path.join(process.cwd(), "open-sse/utils/resourcePressure.ts")
  ).href;
  const script = `
    import assert from 'node:assert/strict';
    import http from 'node:http';
    import https from 'node:https';
    import net from 'node:net';
    import tls from 'node:tls';
    const denied = () => { throw new Error('Native recovery fixture forbids network'); };
    globalThis.fetch = denied;
    http.request = denied; http.get = denied;
    https.request = denied; https.get = denied;
    net.Socket.prototype.connect = denied;
    tls.connect = denied;
    const pressure = await import(${JSON.stringify(moduleUrl)});
    assert.equal(pressure.checkResourcePressureGuard()?.status, 503);
    console.log('CONTROLLED_NATIVE_ABSOLUTE_HEAP_SHED_STARTED');
    setTimeout(() => {
      console.error('NATIVE_SELF_RECOVERY_DEADLINE_EXPIRED');
      process.exit(2);
    }, 8000);
  `;
  try {
    const child = spawnSync(
      process.execPath,
      ["--import", "tsx/esm", "--input-type=module", "--eval", script],
      {
        cwd: process.cwd(),
        env: {
          PATH: process.env.PATH,
          HOME: home,
          TMPDIR: home,
          HEAP_PRESSURE_THRESHOLD_MB: "1",
          OMNIROUTE_PRESSURE_SELF_RESTART: "true",
          OMNIROUTE_PRESSURE_SELF_RESTART_AFTER_MS: "1000",
          DISABLE_SQLITE_AUTO_BACKUP: "true",
        },
        encoding: "utf8",
        timeout: 15000,
        maxBuffer: 1024 * 1024,
      }
    );
    assert.ifError(child.error);
    assert.equal(child.signal, null, "The supervisor must not kill the fixture");
    assert.match(child.stdout, /CONTROLLED_NATIVE_ABSOLUTE_HEAP_SHED_STARTED/);
    assert.equal(child.status, 1, child.stderr);
    assert.match(child.stderr, /critical pressure sustained for \d+ms/);
    assert.match(child.stderr, /exiting with code 1 so the supervisor restarts a clean process/);
    assert.doesNotMatch(child.stderr, /NATIVE_SELF_RECOVERY_DEADLINE_EXPIRED/);
  } finally {
    rmSync(home, { recursive: true, force: true });
  }
});
