# Keep the hardware stack coherent without upgrading unrelated applications.
# The old 6.12 pin avoided a 6.18.45 bnxt_en allocation regression, but its
# Battlemage driver wedges under real use. The hardware input now provides
# Linux 7.2 and released ZFS 2.4.4 (upstream Linux-Maximum: 7.2).
# Do not bypass ZFS's meta.broken/compatibility checks or enable experimental
# kernel support. Do not run zpool upgrade: retained generations must import
# the pools for rollback.
{
  config,
  lib,
  pkgs,
  hardwarePkgs,
  ...
}:
{
  boot.kernelPackages = hardwarePkgs.linuxPackages_7_2;
  boot.zfs.package = hardwarePkgs.zfs_2_4;

  # Existing services/scripts use pkgs.zfs too. Keep their userspace version
  # aligned with the selected module; update firmware through the normal
  # NixOS firmware closure, never overwrite packaged blobs on disk.
  nixpkgs.overlays = [ (_final: _prev: { inherit (hardwarePkgs) zfs_2_4 linux-firmware; }) ];

  # A trial boot is armed explicitly by the operator only after keeping the
  # known-good EFI entry as default and selecting this generation one-shot.
  # If remote validation never disarms it, reboot into that retained default.
  # This is a deployment rollback deadline, not a GPU-reset policy.
  systemd.services.hardware-trial-rollback = {
    description = "Return an unconfirmed hardware trial to the retained boot default";
    unitConfig.ConditionPathExists = "/var/lib/hardware-trial/armed";
    serviceConfig = {
      Type = "oneshot";
      ExecStart = "${pkgs.systemd}/bin/systemctl reboot";
    };
  };
  systemd.timers.hardware-trial-rollback = {
    wantedBy = [ "timers.target" ];
    timerConfig = {
      OnBootSec = "10min";
      AccuracySec = "1s";
    };
  };

  # These are production NixOS assertions, not an optional preflight script.
  # A future stale pin must fail the system build before it can reach boot.
  assertions = [
    {
      assertion = lib.versionAtLeast config.boot.kernelPackages.kernel.version "7.2";
      message = "huitecoya requires the tested Linux 7.2+ Battlemage/BCM57416 stack; do not restore the wedging 6.12 or failed 6.18 NIC workaround.";
    }
    {
      assertion = lib.versionAtLeast config.boot.zfs.package.version "2.4.4";
      message = "huitecoya requires ZFS 2.4.4+ with native Linux 7.2 support; do not hide meta.broken or enable experimental compatibility.";
    }
    {
      assertion =
        config.boot.zfs.package.version
        == config.boot.kernelPackages.${config.boot.zfs.package.kernelModuleAttribute}.version;
      message = "huitecoya ZFS userspace and kernel module versions must match.";
    }
  ];
}
