# Skull King backend (skullking.aldo.pw) — lived directly on the old
# Proxmox HOST rootfs (not in any CT), which is why it was missed until the
# ingress sweep caught its vhost proxying to a dead :8000. FastAPI +
# mongodb + redis, all native/nixpkgs — no foreign binaries needed here.
{ config, pkgs, lib, ... }:
let
  # Source venv was python3.13 (verified: .venv/lib/python3.13/site-packages
  # on the old host) — pyyaml_ft==8.0.0 in the freeze requires >=3.13 and
  # doesn't resolve under 3.12. Match the real source, not a guess.
  py = pkgs.python313;
in
{
  users.users.skullking = { isSystemUser = true; group = "skullking"; home = "/var/lib/skullking"; };
  users.groups.skullking = {};
  systemd.tmpfiles.rules = [
    "d /var/lib/skullking 0750 skullking skullking -"
  ];

  services.mongodb.enable = true;
  # mongodb's nixpkgs package carries the SSPL license, flagged unfree by
  # default. Scoped predicate (not a blanket allowUnfree) — only this
  # package gets the exception, everything else stays gated normally.
  nixpkgs.config.allowUnfreePredicate = pkg: builtins.elem (lib.getName pkg) [ "mongodb" ];
  services.redis.servers.skullking = {
    enable = true;
    port = 6379;
    bind = "127.0.0.1";
  };

  systemd.services.skullking-venv-provision = {
    description = "Provision skullking python venv (one-time, idempotent)";
    wantedBy = [ "multi-user.target" ];
    before = [ "skullking.service" ];
    serviceConfig = { Type = "oneshot"; RemainAfterExit = true; };
    path = [ py pkgs.gcc pkgs.gnumake pkgs.pkg-config ];
    script = ''
      set -eu
      target=/opt/skullking/.venv
      marker=$target/.nix-provisioned
      if [ -f "$marker" ]; then exit 0; fi
      rm -rf "$target"
      ${py}/bin/python3 -m venv "$target"
      "$target/bin/pip" install --upgrade pip --quiet
      "$target/bin/pip" install -r /etc/skullking/requirements.txt --quiet
      # skullking itself was pip-installed EDITABLE against its own source
      # (verified via direct_url.json: "editable": true) — it's not a real
      # PyPI package, so pull it from the copied source tree, not a pin.
      # pyproject.toml derives its version from git tags (setuptools-scm)
      # but the source here has no .git dir (confirmed on the ORIGINAL host
      # too, not an rsync omission) -> pin the version explicitly via the
      # env var setuptools-scm itself documents for exactly this case.
      SETUPTOOLS_SCM_PRETEND_VERSION_FOR_SKULLKING=1.5.2 \
        "$target/bin/pip" install -e /opt/skullking --no-deps --quiet
      touch "$marker"
    '';
  };

  environment.etc."skullking/requirements.txt".source = ./skullking-requirements.txt;

  systemd.services.skullking = {
    description = "Skull King Backend";
    after = [ "network.target" "mongodb.service" "redis-skullking.service" "skullking-venv-provision.service" ];
    wants = [ "mongodb.service" "redis-skullking.service" ];
    requires = [ "skullking-venv-provision.service" ];
    wantedBy = [ "multi-user.target" ];
    environment = {
      MONGODB_HOST = "127.0.0.1";
      BROKER_REDIS_HOST = "127.0.0.1";
    };
    serviceConfig = {
      WorkingDirectory = "/opt/skullking";
      ExecStart = "/opt/skullking/.venv/bin/uvicorn app.main:app --host 127.0.0.1 --port 8000";
      Restart = "always"; RestartSec = 5;
      User = "skullking";
    };
  };
}
