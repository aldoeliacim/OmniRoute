# huitecoya — host configuration.
{ config, pkgs, lib, ... }:
{
  # ── boot ──────────────────────────────────────────────────────────────────
  # Kernel 6.18 — the newest kernel ZFS 2.4.3 actually builds against.
  #
  # Verified in the locked nixpkgs, not assumed: linux_7_0 and linux_6_19 are
  # REMOVED (EOL upstream); zfs_2_4 and zfs_unstable both report broken=1 for
  # 7.1 and 7.2, because both pin the `zfs-2.4.3` tag whose META says
  # Linux-Maximum: 7.0.
  #
  # `enableUnsupportedExperimentalKernel` exists in generic.nix but is NOT
  # reachable from here: it is a parameter of the inner builder, passed as a
  # second positional argument by 2_4.nix, so neither `.override` nor
  # callPackage threads it through — both still yield broken=1 (tested).
  # `overrideAttrs` on meta.broken would only hide the flag without passing
  # --enable-linux-experimental, which is worse than not doing it.
  #
  # WHAT 6.18 COSTS, measured rather than guessed: bmg_desc gains has_flat_ccs
  # and the BATTLEMAGE_G21 subplatform after 6.18. Grepping the whole xe driver
  # at v7.1, BATTLEMAGE_G21 appears in exactly two places — its own definition,
  # and one branch in xe_hwmon.c adjusting a PCIe temperature-sensor bitfield
  # offset. Nothing in xe_gt, xe_guc, xe_display, workarounds or tuning. The
  # card (0xE20B) is in INTEL_BMG_IDS at 6.18 and XE_BATTLEMAGE exists, so
  # transcode, Vulkan and compute all work. Flat CCS is a real loss, but it is
  # an allocation-efficiency feature, not a functional gate.
  #
  # THE UPGRADE: when nixpkgs bumps zfs_unstable past the 2.4.3 tag (OpenZFS
  # master already declares Linux-Maximum: 7.2), this becomes a one-line change
  # to linuxPackages_7_2. The NixOS ZFS module asserts kernel/module
  # compatibility, so a premature bump fails the BUILD — it cannot break boot.
  boot.kernelPackages = pkgs.linuxPackages_6_18;

  boot.loader.systemd-boot.enable = true;
  boot.loader.efi.canTouchEfiVariables = true;
  boot.loader.systemd-boot.configurationLimit = 20;

  boot.supportedFilesystems = [ "zfs" ];
  boot.zfs.package = pkgs.zfs_2_4;
  boot.zfs.forceImportRoot = false;

  # The three data pools. Exported cleanly before the board swap, so no -f and
  # no hostid complaints on import.
  boot.zfs.extraPools = [ "chill" "cloud" "scratch" ];

  boot.kernelParams = [
    # DMA passthrough for host devices; VFIO devices still get translation.
    "iommu=pt"
    "amd_iommu=on"
  ];

  # 64 GiB ARC on a 224 GiB box (7 DIMMs — A1 pulled, see architecture doc).
  boot.extraModprobeConfig = ''
    options zfs zfs_arc_max=68719476736
    options zfs zfs_scan_vdev_limit=67108864
    options zfs zfs_vdev_scrub_max_active=6
  '';

  # ── identity ──────────────────────────────────────────────────────────────
  networking.hostName = "huitecoya";
  # ZFS requires a stable hostId; changing it later makes the pools look
  # foreign and demand -f on import. So it gets picked once, deliberately.
  # 0xfee1dead is LINUX_REBOOT_MAGIC1 (include/uapi/linux/reboot.h) — the
  # value the kernel demands before it will honour reboot(). Fitting for a
  # box whose whole selling point is that a bad rebuild is one reboot away
  # from being undone.
  networking.hostId = "fee1dead";

  time.timeZone = "America/Mexico_City";

  # ── nix ───────────────────────────────────────────────────────────────────
  nix.settings = {
    experimental-features = [ "nix-command" "flakes" ];
    auto-optimise-store = true;
    max-jobs = "auto";
  };
  nix.gc = {
    automatic = true;
    dates = "weekly";
    options = "--delete-older-than 30d";
  };

  # ── the P4608 is one card: mirror the ESP or lose bootability ────────────
  # ZFS mirroring protects the root filesystem, not the bootloader. Without
  # this, losing the half that holds /boot leaves an intact pool on an
  # unbootable machine.
  systemd.services.sync-esp = {
    description = "Mirror ESP to the second P4608 half";
    wantedBy = [ "multi-user.target" ];
    after = [ "local-fs.target" ];
    serviceConfig.Type = "oneshot";
    script = ''
      ${pkgs.rsync}/bin/rsync -a --delete /boot/ /boot-fallback/
    '';
  };
  systemd.timers.sync-esp = {
    wantedBy = [ "timers.target" ];
    timerConfig = { OnCalendar = "daily"; Persistent = true; };
  };

  # ── scrubs ────────────────────────────────────────────────────────────────
  # chill previously took 29 DAYS to scrub at stock tunables, which meant the
  # monthly schedule overlapped itself and the pool was effectively never
  # verified end to end. The raised scan limits above fix the throughput;
  # monthly is then a real cadence rather than an aspiration.
  services.zfs.autoScrub = {
    enable = true;
    interval = "monthly";
    pools = [ "rpool" "chill" "cloud" "scratch" ];
  };
  services.zfs.autoSnapshot = {
    enable = true;
    frequent = 4; hourly = 24; daily = 7; weekly = 4; monthly = 3;
  };

  # ── hardware ──────────────────────────────────────────────────────────────
  hardware.enableRedistributableFirmware = true;
  hardware.cpu.amd.updateMicrocode = true;

  # Arc B580 (Battlemage G21). On the host, so Jellyfin opens /dev/dri
  # directly — no VFIO, no container passthrough, no ReBAR-into-guest problem.
  hardware.graphics = {
    enable = true;
    extraPackages = with pkgs; [
      intel-media-driver
      vpl-gpu-rt          # QSV / oneVPL runtime for Xe
      libvdpau-va-gl
    ];
  };

  # ── RAS ───────────────────────────────────────────────────────────────────
  # A1 is being pulled, but keep the collector: it is how the next memory fault
  # gets caught early rather than found as corruption.
  hardware.rasdaemon.enable = true;

  # ── network ───────────────────────────────────────────────────────────────
  networking.useNetworkd = true;
  networking.nftables.enable = true;

  services.tailscale.enable = true;

  networking.firewall = {
    enable = true;
    trustedInterfaces = [ "tailscale0" ];
    allowedTCPPorts = [ 22 ];
  };

  # ── access ────────────────────────────────────────────────────────────────
  services.openssh = {
    enable = true;
    settings = {
      PasswordAuthentication = false;
      PermitRootLogin = "prohibit-password";
    };
  };

  users.users.aldo = {
    isNormalUser = true;
    extraGroups = [ "wheel" "incus-admin" "video" "render" ];
    openssh.authorizedKeys.keys = [
      # Aldo's canonical key — Eliacim, his actual workstation. This is the one
      # that matters: it is where he sits.
      "ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIO7H+MVIeUiFPAiMeQoFDPbEDh98YK6dPAPzPhSeEdjy wsl@Eliacim"
      # Aldo from quetzalogic — secondary, but a real second way in if the
      # workstation is unavailable. Two independent keys means a lost laptop is
      # not a BMC-console rescue.
      "ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAINWhBKKVS/2mYa5dPpaKkTKsHJ7adj5/3lKqYLFKZ0bB aldo@quetzalogic"
      # hal-agent — me, from quetzalogic. Needed for the ~16 scripts that ssh in.
      "ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIKCj7TqAKSQfch/OSJd4yET/aJ+ucbuGaICeIQy+sGpi hal-agent@quetzalogic"
    ];
  };

  security.sudo.wheelNeedsPassword = false;

  environment.systemPackages = with pkgs; [
    git vim htop tmux
    zfs smartmontools nvme-cli ipmitool
    pciutils usbutils ethtool
    rsync curl jq
  ];

  system.stateVersion = "25.11";
}
