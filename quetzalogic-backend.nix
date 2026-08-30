# quetzalogic-backend — Nexa AI chat assistant API for quetzalogic.tech,
# proxied at /api/ (see nginx sites-available/quetzalogic on the old host).
# Small single-file FastAPI app, python3.13 venv (confirmed from source).
{ pkgs, ... }:
let
  py = pkgs.python313;
in
{
  users = {
    users.quetzalogic-backend = {
      isSystemUser = true;
      group = "quetzalogic-backend";
      home = "/var/lib/quetzalogic-backend";
    };

    groups.quetzalogic-backend = { };
  };
  systemd.tmpfiles.rules = [
    "d /var/lib/quetzalogic-backend 0750 quetzalogic-backend quetzalogic-backend -"
  ];

  systemd.services.quetzalogic-backend-venv-provision = {
    description = "Provision quetzalogic-backend python venv (one-time, idempotent)";
    wantedBy = [ "multi-user.target" ];
    before = [ "quetzalogic-backend.service" ];
    serviceConfig = {
      Type = "oneshot";
      RemainAfterExit = true;
      User = "quetzalogic-backend";
    };
    path = [
      py
      pkgs.gcc
      pkgs.gnumake
      pkgs.pkg-config
    ];
    script = ''
      set -eu
      target=/opt/quetzalogic/backend/.venv
      marker=$target/.nix-provisioned
      if [ -f "$marker" ]; then exit 0; fi
      rm -rf "$target"
      ${py}/bin/python3 -m venv "$target"
      "$target/bin/pip" install --upgrade pip --quiet
      "$target/bin/pip" install -r /etc/quetzalogic-backend/requirements.txt --quiet
      touch "$marker"
    '';
  };

  environment.etc."quetzalogic-backend/requirements.txt".source =
    ./quetzalogic-backend-requirements.txt;

  # Real .env never existed on the old host either (only .env.example) — the
  # service will start and serve, but /chat will 500 until real
  # AI_INFERENCE_URL/API_KEY are added here by hand. Not migration's job to
  # invent credentials that were never captured anywhere.
  environment.etc."quetzalogic-backend.env" = {
    text = ''
      AI_INFERENCE_URL=
      AI_INFERENCE_API_KEY=
      AI_MODEL=gpt-4.1-mini
      AI_INFERENCE_MODE=openai
    '';
    mode = "0640";
  };

  systemd.services.quetzalogic-backend = {
    description = "Quetzalogic Tech Backend Server (FastAPI)";
    after = [
      "network.target"
      "quetzalogic-backend-venv-provision.service"
    ];
    requires = [ "quetzalogic-backend-venv-provision.service" ];
    wantedBy = [ "multi-user.target" ];
    serviceConfig = {
      EnvironmentFile = "/etc/quetzalogic-backend.env";
      WorkingDirectory = "/opt/quetzalogic/backend";
      ExecStart = "/opt/quetzalogic/backend/.venv/bin/uvicorn main:app --host 127.0.0.1 --port 3001";
      Restart = "on-failure";
      RestartSec = 5;
      User = "quetzalogic-backend";
    };
  };
}
