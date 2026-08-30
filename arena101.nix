# Arena101 — Wizard101-style 1v1 PvP gateway (arena101.aldo.pw).
# Rust binary, prebuilt on the old host (target/release/arena-server-gateway).
# Dynamically linked but every dep resolves natively here (glibc/libgcc/libm,
# verified with ldd) — no nix-ld shim needed for this one.
#
# PORT MOVED :8080 -> :8095. On the old Proxmox host arena101 ran on the HOST
# while qbittorrent ran inside CT102's own netns, so :8080 was free for both.
# Native on one box they collide — and qbittorrent won, meaning the public
# arena101.aldo.pw vhost was serving qBittorrent's WebUI to the internet until
# this migration caught it. The matching vhost rewrite lives in ingress.nix.
_: {
  users = {
    users.arena101 = {
      isSystemUser = true;
      group = "arena101";
      home = "/var/lib/arena101";
    };

    groups.arena101 = { };
  };
  systemd.tmpfiles.rules = [
    "d /var/lib/arena101 0750 arena101 arena101 -"
    # ARENA_JWT_SECRET lives here, not in the unit — `systemctl cat` is
    # world-readable and the original author left a note about exactly this.
    "z /etc/arena101.env 0640 arena101 arena101 -"
  ];

  systemd.services.arena101 = {
    description = "Arena101 Gateway (Wizard101-style 1v1 PvP)";
    documentation = [ "https://github.com/aldoeliacim/Arena101" ];
    after = [ "network-online.target" ];
    wants = [ "network-online.target" ];
    wantedBy = [ "multi-user.target" ];
    serviceConfig = {
      Type = "exec";
      User = "arena101";
      Group = "arena101";
      WorkingDirectory = "/opt/arena101";
      EnvironmentFile = "/etc/arena101.env";
      ExecStart = "/opt/arena101/target/release/arena-server-gateway";

      # Rate-limited restart, carried over from the original unit: it once
      # crash-looped every 5s and logged 691 restarts when its binary path
      # went missing, drowning the journal and masking real errors.
      Restart = "on-failure";
      RestartSec = 5;
      StartLimitIntervalSec = 300;
      StartLimitBurst = 5;

      # Hardening, carried over verbatim from the original unit.
      NoNewPrivileges = true;
      PrivateTmp = true;
      ProtectSystem = "strict";
      ProtectHome = true;
      ReadWritePaths = [ "/opt/arena101" ];
      ProtectKernelTunables = true;
      ProtectKernelModules = true;
      ProtectControlGroups = true;
      RestrictSUIDSGID = true;
      LockPersonality = true;

      StandardOutput = "journal";
      StandardError = "journal";
      SyslogIdentifier = "arena101";
    };
  };
}
