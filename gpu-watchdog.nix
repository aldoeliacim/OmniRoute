{ config, pkgs, lib, ... }:
# Auto-recover the Arc B580 when its xe driver falls into an unrecoverable GT
# reset storm (see configuration.nix kernel note: 6.12 is the newest kernel the
# NIC+ZFS constraint allows, and its Battlemage xe support is a stub). Observed
# 2026-08-29: the idle GPU wedged, xe looped "GT0/GT1: trying reset" ~8.5M times,
# and unbind/rebind/FLR all failed — only a full reboot cleared it. Nothing
# caught it, so the box sat half-hung until noticed. This does the noticing.
#
# Detection reads the kernel ring buffer (dmesg), NOT journald: during the storm
# journald rate-limits the kernel spam, so a journalctl count under-reads. We
# check whether the TAIL of the ring buffer is dominated by reset lines —
# immune to both rate-limiting and ring saturation. Healthy = exactly 0.
{
  systemd.services.xe-gpu-watchdog = {
    description = "Reboot the host if the Arc B580 xe driver enters a GT reset storm";
    serviceConfig = {
      Type = "oneshot";
      ExecStart = pkgs.writeShellScript "xe-gpu-watchdog" ''
        set -uo pipefail
        tail=$(${pkgs.util-linux}/bin/dmesg 2>/dev/null | ${pkgs.coreutils}/bin/tail -n 500)
        hits=$(printf '%s\n' "$tail" | ${pkgs.gnugrep}/bin/grep -c 'trying reset' || true)
        if [ "''${hits:-0}" -gt 400 ]; then
          ${pkgs.util-linux}/bin/logger -t xe-gpu-watchdog \
            "xe GT reset storm detected ($hits/500 tail lines) — rebooting to clear wedged Arc B580"
          ${pkgs.coreutils}/bin/sync
          # ponytail: graceful reboot — it self-completed in ~7min tonight despite
          # the wedge. If a future storm hangs shutdown outright, escalate the
          # ExecStart to `systemctl reboot -ff` (immediate reboot() syscall).
          ${pkgs.systemd}/bin/systemctl reboot
        fi
      '';
    };
  };

  systemd.timers.xe-gpu-watchdog = {
    wantedBy = [ "timers.target" ];
    timerConfig = {
      OnBootSec = "3min";
      OnUnitActiveSec = "60s";
      AccuracySec = "10s";
    };
  };
}
