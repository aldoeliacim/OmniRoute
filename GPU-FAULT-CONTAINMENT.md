# GPU fault containment

## What the mechanism guarantees

The GPU monitor cannot reboot the host. It runs as `jellyfin` with only
`CAP_SYSLOG`, no `CAP_SYS_BOOT`, no Unix-domain sockets to the system manager,
read-only kernel controls, private devices and a denied `@reboot` syscall group.
Production NixOS assertions reject weakening those restrictions, replacing the
executable, adding privileged helpers or delegating reboot to service/timer
failure/success/rate-limit actions. The timer can target only its own guard.
This is an OS
boundary, not a convention asking a privileged shell script to behave.

A confirmed Arc failure changes only Jellyfin's `HardwareAccelerationType` to
`none` and `EnableHardwareEncoding` to `false`, through Jellyfin's native API.
It reads the settings back before reporting success. Unrelated settings are
preserved. Intent is saved before the API write so losing its acknowledgement
does not cause an unaccounted or blindly repeated operation. API keys are read
from the existing local database and are never written into the state/logs.

The media server is not restarted. New transcodes use the CPU. An existing
GPU-poisoned playback may need a client retry; this is not seamless migration
of an already-running encoder. The wedged card may require a later planned
maintenance reboot, but that decision is not delegated to the GPU monitor.

## Detection, operation and diagnosis

- Source: kernel ring buffer, not rate-limited journald output.
- Scope: `xe` messages for PCI `0000:83:00.0`.
- Trigger: an explicit device-wedged message or more than 400 reset messages in
  the most recent 500 kernel lines. Other GPUs/drivers do not trigger it.
- Timer: nominal 60 seconds, with 10-second systemd accuracy. The service has a
  20-second start timeout. These are configured bounds, not a measured SLA.
- Healthy samples do not mutate settings or call the Jellyfin API.
- CPU mode is not automatically reversed. Validate the GPU before enabling QSV
  and hardware encoding again in Jellyfin's playback/transcoding settings.
  Do not erase kernel evidence to stop the monitor detecting a genuine fault.
- A missing API key, unavailable API, rejected write or failed readback is a
  failed service, not a falsely successful fallback. The timer can retry.
- State: `/var/lib/chill-gpu-failover/state.json` (private service-owned file).
  `source=operator-replay` labels an explicit test, not a genuine kernel event.
- Read `journalctl -u xe-gpu-watchdog.service` and
  `systemctl status xe-gpu-watchdog.timer` when diagnosing the guard.

## Verified failure exercise

The live exercise deliberately denied GPU devices **only to Jellyfin's cgroup**.
Its native QSV HLS request then failed (negative control). An explicitly labelled
fault replay went through the actual sandboxed production monitor and changed
Jellyfin to verified CPU mode. With GPU access still denied, four concurrent
native HLS requests used `libx264` without GPU initialization. Each supplied
three complete segments that decoded without errors. Both the Jellyfin process
and the host boot remained unchanged. Afterwards, temporary controls were
removed, original acceleration settings restored and native QSV HLS passed.

The four-stream exercise took 15.09 seconds including the negative control,
software requests, cleanup and the restored-GPU check. The monitor was started
explicitly: **15.09 seconds is not an automatic recovery-time guarantee**.
The real GPU was never intentionally wedged or reset.

Automated evidence:
- `python3 -m unittest discover -s chill-automation/gpu -v`: behavioral matrix,
  idempotency, failed/readback writes, lost acknowledgements and resource cleanup.
  This suite is part of the mandatory `chill-automation` system-closure gate.
- `python3 tests/test-gpu-containment.py "$PWD"`: safe production evaluation plus
  a matrix of deliberately weakened configurations, all rejected by real assertions.
- Disposable behavioral mutants were rejected for missed faults, false alarms,
  claiming success without readback and selecting a GPU in the software path.
- A live transient unit with the same sandbox denied Unix-domain socket creation,
  denied opening the kernel emergency-control file for writes and lacked
  `CAP_SYS_BOOT`; socket creation worked in the unsandboxed positive control.
- Reproduce the controlled live test only with no active user transcodes:
  `sudo python3 tests/exercise-gpu-containment.py --selected /absolute/selected.json --output /absolute/private-evidence-directory`.
  The selected JSON records a real Jellyfin `item`, `source` and filesystem `path`;
  it is private runtime input, not a fake fixture or a committed credential.
  This exercise deliberately causes its own failed QA playback before recovery.
- `tests/verify-jellyfin-fallback.py` is an explicit operator-only local HLS
  validator. It uses a unique synthetic device and stops only its QA encoder.

## What this does not guarantee

This contains the known GPU-monitor-induced whole-host outage and verifies a
usable GPU-independent playback path. It cannot make a physical card, kernel,
RAM, storage, power or network infallible. A whole-kernel hang prevents any
same-host failover from running. Stronger availability against that failure
requires an independent failure domain, not stronger wording about this test.
The separate hardware-stack correction remains necessary; this guard does not
replace it or silently downgrade the rest of the machine.
