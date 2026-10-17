{ pkgs, ... }:
# Last-resort recovery if the Arc B580 ever enters another unrecoverable GT
# reset storm. The supported kernel/ZFS/firmware stack is now selected in
# hardware-platform.nix; this watchdog is NOT the driver fix. On the former
# 6.12 stack, an idle GPU wedged and looped "trying reset" millions of times;
# unbind/rebind/FLR failed and only a host reboot restored service.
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
