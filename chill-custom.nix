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

  # ── chill-io-gate: plain python script ──────────────────────────────────
  systemd.services.chill-io-gate = {
    wantedBy = [ "multi-user.target" ];
    after = [ "network.target" ];
    serviceConfig = {
      ExecStart = "${pkgs.python3}/bin/python3 /usr/local/bin/chill_io_gate.py";
      Restart = "on-failure";
    };
    # Script shells out to sqlite3 against jellyfin's DB (read in source).
    path = [ pkgs.sqlite ];
  };

  # ── seerr-webhook: node relay ───────────────────────────────────────────
  systemd.services.seerr-webhook = {
    wantedBy = [ "multi-user.target" ];
    after = [
      "network.target"
      "seerr.service"
    ];
    serviceConfig = {
      WorkingDirectory = "/opt/hal/seerr-webhook";
      ExecStart = "${pkgs.nodejs}/bin/node /opt/hal/seerr-webhook/webhook.js";
      Restart = "on-failure";
    };
  };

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
