# huitecoya — services and virtualisation.
#
# Grounded in the guest audit of 2026-08-24 (docs/hardware/guest-audit-2026-08-24.md),
# which read the enabled systemd units INSIDE each image rather than trusting
# container names. That audit invalidated four earlier assumptions, so nothing
# here is inferred from a hostname.
#
#   CT100 cloud   → Immich (docker-compose)          → COLLAPSES to host
#   CT102 dionysus→ 24 units, 8+ with no packaging   → Incus
#   CT103 observ  → VictoriaMetrics/Logs + grafana   → Incus (no VM/VL modules)
#   CT104         → Firecrawl + Arena gates, 96 GB   → Incus
#   CT105         → hal-tv, whisper-tv, zeroclaw     → Incus
#   CT110         → 4 CI tenants, one paying client  → Incus
#   CT115         → DDSMarketing CI runner           → Incus
#   CT101         → Win11 VM                         → Incus
#   CT107         → discarded (Minecraft is on OCI)
{ pkgs, lib, ... }: {
  # ── the one genuine collapse: Immich (was CT100) ──────────────────────────
  # A single service with a clean nixpkgs module and its data already on the
  # `cloud` pool — the only pool here with real redundancy (a true mirror).
  # Everything else in the fleet is either a multi-service tangle or client
  # work that wants its own trust boundary.
  services.immich = {
    enable = true;
    mediaLocation = "/cloud/immich";
    openFirewall = false; # reached over tailscale0, a trusted iface
    # Module defaults to [::1] (IPv6 loopback only). nginx's proxy_pass is
    # IPv4 127.0.0.1 (inherited from the ported vhost) -> mismatch, silent
    # 502. host="" listens on all interfaces, both families.
    host = "";
  };
  # Immich transcodes video thumbnails; same Arc, same device groups.
  users.users.immich.extraGroups = [
    "video"
    "render"
  ];

  # ── host-level observability ──────────────────────────────────────────────
  # NOT a replacement for CT103: that box runs VictoriaMetrics + VictoriaLogs,
  # neither of which has a nixpkgs module, so it stays an instance. This is
  # only the node exporter so huitecoya itself is scrapeable by it.
  services.prometheus.exporters.node = {
    enable = true;
    enabledCollectors = [
      "systemd"
      "zfs"
    ];
    port = 9100;
    listenAddress = "0.0.0.0"; # CT103's vmagent scrapes this
  };

  # ── cross-compilation on the host ─────────────────────────────────────────
  # aarch64 builds for the OCI boxes, first-class instead of a hand-rolled
  # toolchain inside a container.
  boot.binfmt.emulatedSystems = [ "aarch64-linux" ];
  nix.settings.trusted-users = [ "aldo" ];

  # ── management UI ─────────────────────────────────────────────────────────
  # The BMC covers hardware only — power, KVM console, sensors, SEL. It knows
  # nothing about instances or services. These two together cover what the
  # Proxmox web UI actually did, split across two panes.
  services.cockpit = {
    enable = true;
    port = 9091;
    # mkForce because the module itself defines Origins at normal priority
    # (default "https://localhost:9091"), so a plain assignment collides.
    # Needed: Cockpit validates the Host header, and this is reached over
    # Tailscale as huitecoya, not as localhost.
    # Origins is checked on the login WebSocket, not the page load — a missing
    # origin means the page renders and login silently fails. List every way
    # this box is actually reached: tailnet IP, LAN IP, name, localhost.
    settings.WebService.Origins = lib.mkForce "https://100.64.1.1:9091 https://192.168.1.1:9091 https://huitecoya:9091 https://localhost:9091";
  };

  # ── incus ─────────────────────────────────────────────────────────────────
  virtualisation.incus = {
    enable = true;
    package = pkgs.incus; # 7.3.0 (stable, not LTS) — native-context GPU
    ui.enable = true; # incus-ui-canonical

    preseed = {
      storage_pools = [
        {
          name = "default";
          driver = "zfs";
          # rpool/incus, created by disko with mountpoint=none. NEVER a pool root
          # and never chill/cloud/scratch: upstream states Incus deletes datasets
          # it believes it owns.
          config.source = "rpool/incus";
        }
      ];
      networks = [
        {
          name = "incusbr0";
          type = "bridge";
          config = {
            "ipv4.address" = "10.10.10.1/24";
            "ipv4.nat" = "true";
          };
        }
      ];
      profiles = [
        {
          name = "default";
          devices = {
            eth0 = {
              name = "eth0";
              network = "incusbr0";
              type = "nic";
            };
            root = {
              path = "/";
              pool = "default";
              type = "disk";
            };
          };
        }
      ];
    };
  };

  # Meliland is an imperative restored VM, but its boot and public proxy
  # contract is host policy. Re-assert it after Incus and the tailnet are up so
  # daemon restarts or guest metadata drift cannot silently remove ingress.
  systemd.services.meliland-incus-policy = {
    description = "Apply Meliland Incus boot and proxy policy";
    wantedBy = [ "multi-user.target" ];
    after = [
      "incus-startup.service"
      "network-online.target"
      "tailscaled.service"
    ];
    requires = [ "incus-startup.service" ];
    wants = [
      "network-online.target"
      "tailscaled.service"
    ];
    path = [ pkgs.incus ];
    serviceConfig = {
      Type = "oneshot";
      RemainAfterExit = true;
    };
    script = ''
      incus config set meliland-debian boot.autostart=true
      incus config set meliland-debian boot.autostart.priority=50
      incus config device set meliland-debian java-public \
        listen=tcp:100.64.1.1:25565 connect=tcp:10.10.10.107:25565 nat=true
      incus config device set meliland-debian bedrock-public \
        listen=udp:100.64.1.1:19132 connect=udp:10.10.10.107:19132 nat=true
      if incus config device get meliland-debian bedrock-signaling type >/dev/null 2>&1; then
        incus config device set meliland-debian bedrock-signaling \
          listen=tcp:100.64.1.1:19132 connect=tcp:10.10.10.107:19132 nat=true
      else
        incus config device add meliland-debian bedrock-signaling proxy \
          listen=tcp:100.64.1.1:19132 connect=tcp:10.10.10.107:19132 nat=true
      fi
      if incus config device get meliland-debian bluemap-public type >/dev/null 2>&1; then
        incus config device set meliland-debian bluemap-public \
          listen=tcp:100.64.1.1:8100 connect=tcp:10.10.10.107:8100 nat=true
      else
        incus config device add meliland-debian bluemap-public proxy \
          listen=tcp:100.64.1.1:8100 connect=tcp:10.10.10.107:8100 nat=true
      fi
    '';
  };

  # ── the GPU still goes into a container ──────────────────────────────────
  # Jellyfin lives inside dionysus alongside 23 other units, so passthrough is
  # NOT eliminated by this migration. My earlier claim that it was is withdrawn.
  # It does improve: Incus has a typed `gpu` device, which replaces the current
  # raw `lxc.mount.entry: /dev/dri` plus manual gid/mode juggling:
  #
  #   incus config device add dionysus gpu gpu \
  #     gputype=physical pci=0000:83:00.0
  #
  # Better ergonomics and typed options (gid/mode/uid), same underlying model.

  # ── instances are deliberately NOT declared here ──────────────────────────
  # Seven Incus instances get restored from /cloud/pve-migration-backup by hand.
  # That is not a gap in this config — a Debian/Arch/Windows guest is imperative
  # under any host OS, NixOS included. Declaring them here would buy nothing and
  # imply a reproducibility that does not exist.
  #
  # Restore order (dependencies first):
  #   102 dionysus  — media + chill-* stack, needs /chill and the GPU device
  #   103 observ    — scrapes everything else, bring up early
  #   104, 105      — compute; 105 carries hal-tv + whisper
  #   110, 115      — CI runners (client work: verify tokens before starting)
  #   101 windows   — last, nothing depends on it
}
