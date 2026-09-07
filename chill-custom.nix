# Chill custom services — the quartet + seerr-webhook + kevin monitor.
# Ported from CT102 units verbatim (ExecStart/User/env preserved); payloads
# live in /opt exactly as before. Python venv for chill-payments is rebuilt
# on this OS (old one carried Arch glibc paths) by a oneshot before start.
{ pkgs, ... }:
let
  # Deps from /opt/Chill/pyproject.toml (read, not guessed): flask, requests,
  # stripe, gunicorn.
  chillPython = pkgs.python3.withPackages (
    ps: with ps; [
      gunicorn
      flask
      requests
      stripe
    ]
  );
in
{
  # nix-ld: the chill-portal/studio Go binaries are DYNAMIC (link libc via
  # /lib64/ld-linux-x86-64.so.2 — verified in the ELF interp). nix-ld shims
  # that loader path for foreign binaries. Rebuild-from-source is the cleaner
  # end state; the binaries' source lives in the chill repo — later.
  programs.nix-ld.enable = true;

  # ── chill-portal / chill-studio: foreign Go binaries via nix-ld ─────────
  systemd = {
    services.chill-portal = {
      wantedBy = [ "multi-user.target" ];
      after = [ "network.target" ];
      serviceConfig = {
        User = "root";
        WorkingDirectory = "/opt/chill";
        EnvironmentFile = "/opt/chill/chill-portal.env";
        ExecStart = "/opt/chill/chill-portal";
        Restart = "on-failure";
      };
    };

    services.chill-studio = {
      wantedBy = [ "multi-user.target" ];
      after = [ "network.target" ];
      serviceConfig = {
        User = "root";
        WorkingDirectory = "/opt/chill";
        EnvironmentFile = "/opt/chill/chill-studio.env";
        ExecStart = "/opt/chill/chill-studio";
        Restart = "on-failure";
      };
    };
  };

  # ── chill-payments: gunicorn app; venv rebuilt natively ─────────────────
  # Old unit: /opt/Chill/.venv/bin/python3 -m gunicorn -b 192.168.1.3:8089
  # 192.168.1.3 was the CT's OWN address; here we bind localhost + vmbr0.
  # ponytail: bind changed 192.168.1.3 -> 0.0.0.0; revisit if ingress rules
  # depended on the exact address.
  systemd.services.chill-payments = {
    wantedBy = [ "multi-user.target" ];
    after = [ "network.target" ];
    serviceConfig = {
      User = "aldo";
      WorkingDirectory = "/opt/Chill";
      EnvironmentFile = "/opt/Chill/.env";
      ExecStart = "${chillPython}/bin/python3 -m gunicorn --workers 1 -b 0.0.0.0:8089 app:app";
      Restart = "on-failure";
    };
  };

  # Explicit batch boundary, not an executable-name match across all services.
  systemd.slices.chill-batch.sliceConfig = {
    CPUWeight = 10;
    IOWeight = 10;
  };
  environment.systemPackages = [
    (pkgs.writeShellScriptBin "chill-batch" ''
      set -euo pipefail
      if [ "$EUID" -ne 0 ] || [ "$#" -eq 0 ]; then
        printf 'Usage: sudo chill-batch COMMAND [ARGS...]\n' >&2
        exit 2
      fi
      exec ${pkgs.systemd}/bin/systemd-run --quiet --collect --wait --pipe \
        --slice=chill-batch.slice --property=UMask=0002 \
        --property=Nice=10 --property=IOSchedulingClass=idle "$@"
    '')
  ];
  systemd.services.chill-io-gate = {
    wantedBy = [ "multi-user.target" ];
    after = [
      "network.target"
      "jellyfin.service"
      "qbittorrent.service"
    ];
    serviceConfig = {
      StateDirectory = "chill-io-gate";
      StateDirectoryMode = "0700";
      UMask = "0077";
      LoadCredential = "jellyfin-key:/etc/chill-secrets/jellyfin-key";
      ExecStart = "${pkgs.python3}/bin/python3 ${./chill-automation/io}/chill_io_gate.py --jellyfin-key-file %d/jellyfin-key --batch-cgroup /chill.slice/chill-batch.slice --apply";
      ExecStopPost = "${pkgs.python3}/bin/python3 ${./chill-automation/io}/chill_io_gate.py --jellyfin-key-file %d/jellyfin-key --batch-cgroup /chill.slice/chill-batch.slice --apply --cleanup";
      Restart = "on-failure";
      RestartSec = 5;
      TimeoutStopSec = 180;
      NoNewPrivileges = true;
      ProtectSystem = "strict";
      ProtectHome = true;
      ProtectKernelTunables = true;
      ProtectKernelModules = true;
      ProtectControlGroups = true;
      RestrictSUIDSGID = true;
    };
  };
  # Seerr's native Telegram integration replaces the unauthenticated,
  # non-delivering node relay. Its old unit is intentionally removed.

  # ── hal-kevin-monitor ───────────────────────────────────────────────────
  systemd.services.hal-kevin-monitor = {
    wantedBy = [ "multi-user.target" ];
    after = [ "network.target" ];
    serviceConfig = {
      User = "root";
      ExecStart = "/opt/hal-kevin-monitor/monitor.sh";
      Restart = "on-failure";
    };
    path = [
      pkgs.bash
      pkgs.curl
      pkgs.jq
      pkgs.inotify-tools
    ];
  };
}
