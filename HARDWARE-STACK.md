# Hardware stack and safe trial boots

## Why the separate pin exists

Keep application packages on the existing `nixpkgs` input. `nixpkgs-hardware`
updates only the kernel package set, ZFS and linux-firmware. Do not globally
update the application lock to repair a driver.

The previous Linux 6.12.104 pin avoided a measured BCM57416 `bnxt_alloc_mem`
`-EINVAL` regression on 6.18.45, but its early Battlemage support repeatedly
wedged the Arc B580. The GPU watchdog rebooted the whole host on a reset storm;
that restored service without fixing the driver stack.

`hardware-platform.nix` selects Linux 7.2.10, released ZFS 2.4.4 and firmware
20260916 from locked nixpkgs revision
`55bfb4d7437bd4e09ab7cba58a43bd68eb310044`. The official ZFS recipe declares
Linux support through 7.2; no experimental-kernel flag or broken-package
suppression is used. Kernel-module and userspace ZFS versions must match.

Sources:
- https://github.com/NixOS/nixpkgs/blob/55bfb4d7437bd4e09ab7cba58a43bd68eb310044/pkgs/os-specific/linux/zfs/2_4.nix
- https://github.com/NixOS/nixpkgs/blob/55bfb4d7437bd4e09ab7cba58a43bd68eb310044/pkgs/os-specific/linux/zfs/generic.nix

Run `bash tests/test-gpu-platform.sh "$PWD"` before a deployment. It evaluates
the full production configuration, then proves that restoring 6.12, restoring
the 6.18 NIC workaround, or selecting old ZFS fails a production assertion.
The ordinary system build also realizes the existing formatting, statix,
deadnix, automation and real remux gates. Do not disable any of these gates.

## Trial a hardware generation without losing your previous default

1. Build the new system and inspect `nix store diff-closures` before activation.
2. Preserve the current booted generation and identify its exact EFI entry with
   `bootctl list`. Use `nixos-rebuild boot`, not `switch`, for a kernel change:
   a live switch cannot replace the running kernel and can restart ZFS userspace.
3. Set the previous entry as EFI default with `bootctl set-default`, and the
   candidate as `bootctl set-oneshot`. Read `bootctl status` back. Mirror the ESP
   with `systemctl start sync-esp.service`.
4. Only after those checks, arm `/var/lib/hardware-trial/armed` as a root-owned
   file recording both system paths and EFI IDs. Reboot normally.
5. The candidate's `hardware-trial-rollback.timer` gives remote validation ten
   minutes after boot. If the marker remains, the service reboots into the
   retained default. This timer is only a trial-deployment safeguard, not a
   GPU fault-recovery mechanism. It cannot rescue a firmware hang that never
   reaches systemd; working out-of-band access is still preferable.
6. Confirm the **booted** kernel, working NIC, imported pools and public health.
   Move the marker to a confirmation record, then stop the timer. Run real GPU
   decode/encode, native Jellyfin HLS and compute tests before promotion.
7. After those pass, set the candidate EFI entry as default and read it back.
   Keep the old generation for rollback. Never run `zpool upgrade` during this
   procedure: pool feature changes would compromise rollback compatibility.

## GPU failure must not trigger a whole-host outage

`gpu-watchdog.nix` now contains the known fault with verified Jellyfin CPU
failover instead of requesting a host reboot. Its sandbox prohibits host reboot
mechanisms and production assertions reject weakening that isolation. A live
negative-control exercise verified four native software HLS streams while GPU
access was denied, without restarting Jellyfin or the host. Read
[GPU-FAULT-CONTAINMENT.md](GPU-FAULT-CONTAINMENT.md) for the exact scope, explicit
failure-replay procedure and limits. The guarded hardware **trial** rollback is
separate and remains inactive unless explicitly armed.

## Verification and limits

Verified after booting this stack: BCM57416 link up at 1 Gbit/s; all four pools
healthy; matching ZFS userspace/module 2.4.4; zero failed units. Four concurrent
4K HEVC 10-bit to H.264 1080p VAAPI streams each completed a five-minute realtime
run; all produced files decoded completely without errors. Native Jellyfin QSV
HLS served three complete, decodable H.264/AAC segments after a seek, and a
2048-square XPU matrix multiplication passed. No xe reset/wedge or bnxt failure
was logged during these checks. This is finite test evidence, not a claim that
an intermittent driver fault can never recur.

The thirteen optional-library warnings in the initrd builder are identical to
the retained 6.12 generation's warnings; they were compared before booting,
not dismissed from the candidate log alone.

Separate unresolved conditions require their own decisions: media/download
capacity pressure, historical corrected ECC errors, a full BMC SEL, and BMC
network access. Do not delete media, clear hardware evidence, flash firmware
or disable error reporting to make this driver repair look cleaner.
