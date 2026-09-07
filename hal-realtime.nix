# hal-realtime — HAL voice realtime WebSocket (TLS-only, port 8765).
#
# WSS server for the ReSpeaker XVF3800 + XIAO ESP32S3 room endpoint (protocol
# v1). The server code lives in the hal-tv repo worktree checkout
# (/opt/hal-tv, branch feat/xvf3800-realtime until merged to main); this
# module provisions a small stdlib+websockets+webrtcvad venv once,
# idempotently, then runs `python -m realtime` with TLS key/cert and the
# device token map under /var/lib/hal-realtime (mode 0700/0600, root-owned).
#
# Standalone by design: it does NOT touch brain/hal_tv_brain.py or the TV
# button flow. Brain integration (VAD->STT->turn) arrives later via the
# hooks seam; this service only needs to accept frames and close cleanly.
{ pkgs, ... }:
let
  py = pkgs.python314;
in
{
  users = {
    users.hal-realtime = {
      isSystemUser = true;
      group = "hal-realtime";
      home = "/var/lib/hal-realtime";
    };

    groups.hal-realtime = { };
  };

  # XIAO endpoints and the TV LAN live on 192.168.0.0/16; tailnet on
  # 100.64.0.0/10. Port 8765 only.
  networking.firewall.allowedTCPPorts = [ 8765 ];

  # Provision the venv once, idempotently: skip if the marker file (written
  # only on a clean pip install) already exists, so a switch doesn't re-pull
  # wheels every activation.
  systemd.services.hal-realtime-venvs-provision = {
    description = "Provision hal-realtime python venv (one-time, idempotent)";
    wantedBy = [ "multi-user.target" ];
    before = [ "hal-realtime.service" ];
    serviceConfig = {
      Type = "oneshot";
      RemainAfterExit = true;
      User = "root";
    };
    path = [
      py
      pkgs.gcc
    ];
    script = ''
      set -eu
      target=/var/lib/hal-realtime/venv
      marker=$target/.nix-provisioned
      if [ -f "$marker" ]; then exit 0; fi
      echo "provisioning hal-realtime venv at $target"
      rm -rf "$target" # wipe any partial venv from a prior failed attempt
      install -d -o hal-realtime -g hal-realtime -m 0750 /var/lib/hal-realtime
      ${py}/bin/python3 -m venv "$target"
      "$target/bin/pip" install --upgrade pip --quiet
      "$target/bin/pip" install "websockets>=15.0,<17" "webrtcvad-wheels==2.0.14" --quiet
      chown -R hal-realtime:hal-realtime "$target"
      touch "$marker"
    '';
  };

  systemd.services.hal-realtime = {
    description = "HAL realtime WSS server (XVF3800 room endpoint, protocol v1)";
    wantedBy = [ "multi-user.target" ];
    after = [
      "network-online.target"
      "hal-realtime-venvs-provision.service"
    ];
    wants = [ "network-online.target" ];
    requires = [ "hal-realtime-venvs-provision.service" ];
    environment.HAL_REALTIME_DEVICES = "/var/lib/hal-realtime/devices.json";
    environment.HAL_REALTIME_CERT = "/var/lib/hal-realtime/tls/server-cert.pem";
    environment.HAL_REALTIME_KEY = "/var/lib/hal-realtime/tls/server-key.pem";
    environment.HAL_REALTIME_HOST = "0.0.0.0";
    environment.HAL_REALTIME_PORT = "8765";
    environment.PYTHONPATH = "/opt/hal-tv";
    serviceConfig = {
      WorkingDirectory = "/var/lib/hal-realtime";
      ExecStart = "/var/lib/hal-realtime/venv/bin/python -m realtime";
      Restart = "always";
      RestartSec = 5;
      User = "hal-realtime";
      # TLS key + device tokens are root-owned 0600; the service user needs
      # read access without widening perms. Supplementary group is empty on
      # purpose — access comes from the tmpfiles ACL below, not group grant.
      SupplementaryGroups = [ ];
      NoNewPrivileges = true;
      ProtectSystem = "strict";
      ProtectHome = true;
      PrivateTmp = true;
      ProtectKernelTunables = true;
      ProtectKernelModules = true;
      ProtectControlGroups = true;
      ProtectProc = "invisible";
      LockPersonality = true;
      MemoryDenyWriteExecute = true;
      RestrictNamespaces = true;
      RestrictAddressFamilies = [
        "AF_UNIX"
        "AF_INET"
        "AF_INET6"
      ];
      ReadWritePaths = [ "/var/lib/hal-realtime" ];
    };
  };

  # hal-realtime user must read root-owned 0600 secrets without widening
  # them: filesystem ACLs, refreshed on every activation.
  system.activationScripts.halRealtimeSecrets.text = ''
    ${pkgs.acl}/bin/setfacl -m u:hal-realtime:r /var/lib/hal-realtime/devices.json 2>/dev/null || true
    ${pkgs.acl}/bin/setfacl -m u:hal-realtime:r /var/lib/hal-realtime/tls/server-cert.pem 2>/dev/null || true
    ${pkgs.acl}/bin/setfacl -m u:hal-realtime:r /var/lib/hal-realtime/tls/server-key.pem 2>/dev/null || true
    ${pkgs.acl}/bin/setfacl -m u:hal-realtime:rx /var/lib/hal-realtime/tls 2>/dev/null || true
  '';
}
