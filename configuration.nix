# huitecoya — host configuration.
{ pkgs, lib, ... }: {
  # ── unfree allowlist ────────────────────────────────────────────────────────
  # allowUnfreePredicate is a SINGLE host-wide function, so every unfree
  # exception on this machine must be listed here — defining it in two modules
  # is a config conflict. Scoped by name (not a blanket allowUnfree):
  #   mongodb              — SSPL, needed by skullking.nix
  #   xone-dongle-firmware — extracted MS Xbox dongle firmware, needed by the
  #                          hardware.xone controller driver in retro-station.nix
  nixpkgs.config.allowUnfreePredicate =
    pkg:
    builtins.elem (lib.getName pkg) [
      "mongodb"
      "xone-dongle-firmware"
      # libretro cores whose upstream licenses are non-commercial or
      # unfreeRedistributable (MAME's own license, the SNES9x and
      # Genesis-Plus-GX non-commercial clauses, etc.). retro-station.nix
      # installs EVERY libretro core; without these entries the whole
      # retroarch derivation refuses to evaluate and ES-DE loses all libretro
      # systems at once. Enumerated by name on purpose — a blanket
      # allowUnfree here would silently green-light unfree packages host-wide.
      # Derived from the locked nixpkgs, not guessed: these are exactly the
      # cores whose meta.license has free = false.
      "libretro-fbalpha2012"
      "libretro-fbneo"
      "libretro-fmsx"
      "libretro-genesis-plus-gx"
      "libretro-mame2000"
      "libretro-mame2003"
      "libretro-mame2003-plus"
      "libretro-mame2010"
      "libretro-mame2015"
      "libretro-opera"
      "libretro-picodrive"
      "libretro-snes9x"
      "libretro-snes9x2002"
      "libretro-snes9x2005"
      "libretro-snes9x2005-plus"
      "libretro-snes9x2010"
    ];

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
  # Kernel 6.12 LTS — NOT 6.18, and the reason is measured, not preference:
  # on 6.18.45 the BCM57416's bnxt_en driver fails `bnxt_alloc_mem err:
  # ffffffea` (-EINVAL) on BOTH ports the moment ANY config brings the link
  # up — verified identical across three separate journald boots on this
  # exact machine, with a plain-DHCP config (so it is not the bridge). The
  # NIC works on Proxmox's 7.0.14 kernel, so the regression window is
  # 6.18 ≤ bug < 7.0. ZFS 2.4.3 builds against 6.12 (broken="" verified) but
  # caps below 7.1, so 6.12 is the newest kernel where BOTH the NIC and ZFS
  # work today.
  #
  # COST: the Arc B580's bmg_desc in 6.12 is a stub (no has_flat_ccs, no G21,
  # no thermal mailbox). Acceptable: the GPU consumer (dionysus/Jellyfin) is
  # not migrated yet. When nixpkgs ZFS supports 7.1+, one-line bump fixes the
  # GPU fully AND clears the bnxt window. The ZFS module asserts kernel
  # compatibility, so a premature bump fails the BUILD, never the boot.
  boot.kernelPackages = pkgs.linuxPackages_6_12;

  boot = {
    loader.systemd-boot.enable = true;

    loader.efi.canTouchEfiVariables = true;

    loader.systemd-boot.configurationLimit = 20;
  };

  boot = {
    supportedFilesystems = [ "zfs" ];

    zfs.package = pkgs.zfs_2_4;

    zfs.forceImportRoot = false;
  };

  # The three data pools. Exported cleanly before the board swap, so no -f and
  # no hostid complaints on import.
  boot.zfs.extraPools = [
    "chill"
    "cloud"
    "scratch"
  ];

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
  networking = {
    hostName = "huitecoya";

    # ZFS requires a stable hostId; changing it later makes the pools look
    # foreign and demand -f on import. So it gets picked once, deliberately.
    # 0xfee1dead is LINUX_REBOOT_MAGIC1 (include/uapi/linux/reboot.h) — the
    # value the kernel demands before it will honour reboot(). Fitting for a
    # box whose whole selling point is that a bad rebuild is one reboot away
    # from being undone.
    hostId = "fee1dead";
  };

  time.timeZone = "America/Mexico_City";

  # ── nix ───────────────────────────────────────────────────────────────────
  nix = {
    settings = {
      experimental-features = [
        "nix-command"
        "flakes"
      ];
      auto-optimise-store = true;
      max-jobs = "auto";
    };

    gc = {
      automatic = true;
      dates = "weekly";
      options = "--delete-older-than 30d";
    };
  };

  # ── the P4608 is one card: mirror the ESP or lose bootability ────────────
  # ZFS mirroring protects the root filesystem, not the bootloader. Without
  # this, losing the half that holds /boot leaves an intact pool on an
  # unbootable machine.
  systemd = {
    services.sync-esp = {
      description = "Mirror ESP to the second P4608 half";
      wantedBy = [ "multi-user.target" ];
      after = [ "local-fs.target" ];
      serviceConfig.Type = "oneshot";
      script = ''
        ${pkgs.rsync}/bin/rsync -a --delete /boot/ /boot-fallback/
      '';
    };

    timers.sync-esp = {
      wantedBy = [ "timers.target" ];
      timerConfig = {
        OnCalendar = "daily";
        Persistent = true;
      };
    };
  };

  # Cold archive receives media with POSIX ACLs from chill. A fresh cloud
  # pool defaults acltype=off; preserve ACLs for recoverable, byte-faithful moves.
  systemd.services.cloud-media-acl = {
    description = "Enable POSIX ACLs on cloud cold archive";
    wantedBy = [ "multi-user.target" ];
    after = [ "zfs-mount.service" ];
    requires = [ "zfs-mount.service" ];
    serviceConfig = {
      Type = "oneshot";
      RemainAfterExit = true;
      ExecStart = "${pkgs.zfs}/bin/zfs set acltype=posix cloud";
    };
  };

  # ── scrubs ────────────────────────────────────────────────────────────────
  # chill previously took 29 DAYS to scrub at stock tunables, which meant the
  # monthly schedule overlapped itself and the pool was effectively never
  # verified end to end. The raised scan limits above fix the throughput;
  # monthly is then a real cadence rather than an aspiration.
  services = {
    zfs.autoScrub = {
      enable = true;
      interval = "monthly";
      pools = [
        "rpool"
        "chill"
        "cloud"
        "scratch"
      ];
    };

    zfs.autoSnapshot = {
      enable = true;
      frequent = 4;
      hourly = 24;
      daily = 7;
      weekly = 4;
      monthly = 3;
    };
  };

  # ── hardware ──────────────────────────────────────────────────────────────
  hardware = {
    enableRedistributableFirmware = true;

    cpu.amd.updateMicrocode = true;
  };

  # Arc B580 (Battlemage G21). On the host, so Jellyfin opens /dev/dri
  # directly — no VFIO, no container passthrough, no ReBAR-into-guest problem.
  hardware.graphics = {
    enable = true;
    extraPackages = with pkgs; [
      intel-media-driver
      vpl-gpu-rt # QSV / oneVPL runtime for Xe
      libvdpau-va-gl
      intel-compute-runtime # OpenCL (default 'out' output)
      intel-compute-runtime.drivers # Level-Zero backend (libze_intel_gpu.so) —
      # SEPARATE output from 'out'; extraPackages
      # only wires the default output, so torch
      # XPU (needs Level-Zero, not OpenCL) silently
      # saw device count 0 without this explicit ref.
      level-zero # the loader itself (libze_loader.so)
      intel-graphics-compiler # libigc.so.2 / libigdfcl.so.2 — JIT
      # compiler the GPU driver calls into to
      # build kernels at runtime. Listed as a
      # BUILD dep of compute-runtime already,
      # but that doesn't put it on the runtime
      # lib path — needs its own explicit ref,
      # same pattern as .drivers above.
    ];
  };

  # ── RAS ───────────────────────────────────────────────────────────────────
  # A1 is being pulled, but keep the collector: it is how the next memory fault
  # gets caught early rather than found as corruption.
  hardware.rasdaemon.enable = true;

  # ── network ───────────────────────────────────────────────────────────────
  # Carried over from Proxmox's /etc/network/interfaces (saved in
  # docs/hardware/pve-guest-configs/network-interfaces.txt):
  #
  #   auto vmbr0
  #   iface vmbr0 inet static
  #       address 192.168.1.1/24
  #       gateway 192.168.1.254
  #       bridge-ports lan0
  #
  # The FIRST install shipped `networking.useNetworkd = true` and NOTHING else,
  # so systemd-networkd came up managing no interfaces and the box booted with
  # no address at all. That is the whole reason this file exists in this shape.
  #
  # It is a BRIDGE, not a plain address, and the name matters: all 8 guests
  # have `net0: ...,bridge=vmbr0,...`. Keeping the name means their configs
  # port across unchanged.
  #
  # `lan0` was a Proxmox-era persistent rename of the onboard BCM57416 port.
  # NOT reproduced here by MAC, deliberately: I never recorded lan0's MAC while
  # the old system was up, and the only candidate I had was a guess derived by
  # decrementing the BMC's (9c:6b:00:f4:39:35). A wrong MAC means the .link file
  # matches nothing, the bridge gets no port, and the box boots headless again —
  # exactly the failure this section exists to fix.
  #
  # So the bridge matches the onboard NIC by DRIVER instead, which is true
  # regardless of naming or PCI order. Both BCM57416 ports use bnxt_en; the
  # second is unplugged (`Link detected: no`), so enslaving both is harmless
  # and the bridge comes up on whichever is live.
  #
  # ponytail: driver-match enslaves both onboard ports. Pin by MAC with a
  # systemd.network.links entry once the real address is read off the booted
  # system — `ip -o link show` on first successful boot.
  networking = {
    useNetworkd = true;

    useDHCP = false;
  };

  systemd.network = {
    enable = true;

    netdevs."20-vmbr0" = {
      netdevConfig = {
        Name = "vmbr0";
        Kind = "bridge";
      };
    };

    networks."30-onboard" = {
      # Match by NAME, not Driver=. Driver=bnxt_en silently matched nothing on
      # the first real boot (journal: vmbr0 configured, physical NICs never
      # touched, bridge portless). Names are proven stable across all logged
      # boots: enp66s0f0np0 / enp66s0f1np1 (PCI path 42:00.x doesn't shift).
      # Real MACs, from the 6.12 boot journal, if a stricter pin is ever
      # wanted: 9c:6b:00:f4:2a:31 (port0), 9c:6b:00:f4:30:33 (port1).
      matchConfig.Name = "enp66s0f*";
      networkConfig.Bridge = "vmbr0";
      linkConfig.RequiredForOnline = "no";
    };

    networks."40-vmbr0" = {
      matchConfig.Name = "vmbr0";
      address = [ "192.168.1.1/24" ];
      routes = [ { Gateway = "192.168.1.254"; } ];
      networkConfig = {
        DNS = [
          "192.168.1.254"
          "1.1.1.1"
        ];
        # Single-port bridge, no guests during boot: don't stall ~30s waiting
        # for STP convergence before the link is usable.
        ConfigureWithoutCarrier = true;
      };
      linkConfig.RequiredForOnline = "routable";
    };
  };

  networking.nftables.enable = true;

  services.tailscale = {
    enable = true;
    useRoutingFeatures = "both";
    # The old `pve` node advertised the homelab LAN; that node was deleted on
    # rebuild, so huitecoya registered fresh WITHOUT it and 192.168.1.0/24
    # became unreachable over the tailnet (verified 2026-08-25: .1, .254 and
    # the BMC at .9 all unreachable). Re-advertise so off-LAN access — and BMC
    # access during an outage — works again. Routes still need approval:
    #   headscale nodes approve-routes -i <id> -r 192.168.1.0/24
    extraUpFlags = [ "--advertise-routes=192.168.1.0/24" ];
  };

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
    extraGroups = [
      "wheel"
      "incus-admin"
      "video"
      "render"
    ];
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
    git
    vim
    htop
    tmux
    zfs
    smartmontools
    nvme-cli
    ipmitool
    pciutils
    dmidecode
    usbutils
    ethtool
    rsync
    curl
    jq
    fastfetch

    # llama.cpp build toolchain (Qwen3.8-Flash-Next local inference).
    # nixpkgs' llama-cpp is pinned to b10408 (2026-08-13), which PREDATES
    # qwen3.8-flash-next support (model released 2026-08-26, qwen4exp fixes
    # still landing). We build from source instead; these are the deps.
    gcc
    cmake
    ninja
    git

    ffmpeg-full
    mediainfo
    mkvtoolnix-cli
    bc
    openssl
    yt-dlp
    (python3.withPackages (ps: with ps; [ numpy ]))
    codex
    android-tools # adb: drives the living-room BRAVIA over TCP 5555
    sqlite
  ];

  # fastfetch config. Placed under /etc/xdg (which is in XDG_CONFIG_DIRS by
  # default on NixOS) rather than /etc/fastfetch — upstream docs only ever
  # promise ~/.config/fastfetch and the XDG search path, never a bare /etc.
  # "$schema" takes the raw URL as a plain string; editors resolve it for
  # IntelliSense, fastfetch never fetches it at runtime.
  environment.etc."xdg/fastfetch/config.jsonc".text = ''
    {
      "$schema": "https://github.com/fastfetch-cli/fastfetch/raw/dev/doc/json_schema.json",
      "logo": {
          "type": "builtin",
          "source": "nixos",
          "padding": {
              "top": 1
          }
      },
      "modules": [
          "title",
          "separator",
          "os",
          "host",
          "kernel",
          "uptime",
          "packages",
          "shell",
          "terminal",
          "cpu",
          "gpu",
          "memory",
          "break",
          "colors"
      ]
    }
  '';

  system.stateVersion = "25.11";
}
