# arena101-runner.nix — self-hosted GitHub Actions runner for Arena101 deploys.
#
# The runner runs ON the origin box (huitecoya). Hosted runners never worked
# here: aldo.pw resolves only to Cloudflare proxy addresses, which terminate
# 80/443 and do not forward SSH, so every hosted-runner attempt died with
# "connect to host aldo.pw port 22: Network is unreachable". Deploying from
# inside the network removes the SSH hop entirely.
#
# SECURITY POSTURE
# ----------------
# The runner account is `arenaprod` and it is DELIBERATELY NOT in the
# `arena101` group. That group can read /etc/arena101.env, which holds
# ARENA_JWT_SECRET. The runner gets exactly two sudo commands and nothing
# else -- see security.sudo.extraRules below.
#
# WHY THIS IS DECLARATIVE (AND NOT A DROPPED-IN FILE)
# ---------------------------------------------------
# huitecoya is NixOS. /etc/systemd/system and /etc/sudoers are read-only
# symlinks into /nix/store: a hand-placed unit file or a
# /etc/sudoers.d/ drop-in is silently discarded on the next rebuild (and on
# reboot). So the unit, the user, the sudo rule and the ACLs are declared here
# and materialised by nixos-rebuild.
#
# NIXOS RUNTIME GAPS THIS FILE WORKS AROUND
# -----------------------------------------
# 1. There is no /bin/bash on NixOS -- only /bin/sh (-> bash-interactive).
#    The runner's own scripts use #!/bin/bash, and GitHub Actions step
#    scripts default to bash too, so the unit supplies a real bash on PATH.
# 2. The .NET runner aborts at startup on NixOS with "Couldn't find a valid
#    ICU package installed on the system". It needs libicu on LD_LIBRARY_PATH
#    (ICU major 78) -- or DOTNET_SYSTEM_GLOBALIZATION_INVARIANT=1, which we
#    avoid because the runner formats dates/times for logs and invariant mode
#    silently degrades that.
# 3. libstdc++.so.6 is not on the default loader path, so the bundled node
#    (and anything else C++) needs the gcc lib dir on LD_LIBRARY_PATH.
# 4. OpenSSL 3 is not on the default loader path either; the runner's TLS
#    stack dlopens libssl.so.3.
#
# The library paths below are nixpkgs-derived store paths. They are pinned by
# `pkgs` (the same nixpkgs the flake pins), so a nixpkgs bump moves them
# together with the store garbage collector rather than leaving a dangling
# reference.

{ pkgs, ... }:
let
  runnerHome = "/home/arenaprod";
  runnerDir = "${runnerHome}/actions-runner";

  # The libraries the runner's .NET host and its bundled node need at runtime,
  # expressed as store paths so the reference stays valid across rebuilds.
  icuLib = "${pkgs.icu}/lib";
  gccLib = "${pkgs.gcc.cc.lib}/lib";
  opensslLib = "${pkgs.openssl_3.out}/lib";

  runnerLibPath = "${icuLib}:${gccLib}:${opensslLib}";

  # Pinned CI toolchain, world-readable, copied out of /home/aldo (mode 700,
  # so the runner user cannot read it in place).
  toolsDir = "/opt/arena101-ci-tools";

  # GitHub's own svc.sh installs a unit named exactly this on Linux; we
  # declare it here instead so the runner is supervised by systemd from the
  # start rather than by a file svc.sh drops into the store-backed /etc.
  unitName = "actions.runner.aldoeliacim-Arena101.arena101-prod";
in
{
  users.users.arenaprod = {
    isNormalUser = true;
    description = "Arena101 GitHub Actions runner (self-hosted, arena101-prod)";
    # NOT in the `arena101` group on purpose: that group can read
    # /etc/arena101.env (ARENA_JWT_SECRET).
    group = "users";
    home = runnerHome;
    createHome = true;
    # No password: the account is only ever reached via systemd and the two
    # whitelisted sudo commands, never by an interactive login.
    password = "!";
  };

  # The runner writes the built web bundle into /opt/arena101/web/dist, then
  # swaps it into place. /opt/arena101 is owned by uid 1004 (the deploy
  # account), not by arena101 -- and the arena101 service reads the dist
  # directory at request time. So the runner needs write access to that
  # subtree and the arena101 service needs read access to what the runner
  # publishes.
  #
  # The publish step in deploy.yml creates the staging directory as a
  # SIBLING of the live one ("${DEST}.incoming.$$"), so the runner needs
  # write on the PARENT (/opt/arena101/web) as well as on the dist subtree,
  # otherwise it cannot create the sibling or rename it over the live dir.
  #
  # nixpkgs has no `security.acl` option, so the ACLs are applied by a
  # tmpfiles rule (systemd-tmpfiles 261 supports "+u:" and "+d:u:" ACL
  # arguments) plus a one-shot activation script that walks the tree.
  #
  # The default ACLs are what make the publish step's `cp -a` inherit the
  # arena101 read permission onto every published file -- deploy.yml asserts
  # exactly that with getfacl. The default ACL must therefore live on
  # /opt/arena101/web, so files created in the staging sibling inherit it.
  systemd.tmpfiles.rules = [
    "d /opt/arena101/web 0755 1004 1004 - +d:u:983:r-x +d:u:1001:rwx +d:u:1004:rwx"
    "d /opt/arena101/web/dist 0755 1004 1004 - +d:u:983:r-x +d:u:1001:rwx +d:u:1004:rwx"
  ];

  # Exactly two commands, no password, no environment overrides.
  #
  # The sudoers command must be spelled exactly as invoked: sudo matches the
  # literal path in the rule, NOT the symlink-resolved target (verified
  # empirically on this host: a rule for a symlink path matches invocation
  # through that symlink and does NOT match the resolved target). So the
  # rule names the exact path the workflow invokes.
  #
  # The workflows call `sudo -n /bin/systemctl restart arena101.service`.
  # On NixOS there is no /bin/systemctl -- but /bin IS a writable,
  # non-store directory on this host, so we create that symlink ourselves
  # (see the activation script below). Granting the rule against /bin/systemctl
  # therefore matches the workflows verbatim, and the symlink points at the
  # pinned systemd store path.
  #
  # NOTE the deliberate absence of any rule granting access to
  # /etc/arena101.env: the runner must never read the JWT secret.
  security.sudo.extraRules = [
    {
      users = [ "arenaprod" ];
      commands = [
        {
          # Restart the gateway after a deploy.
          command = "/bin/systemctl restart arena101.service";
          options = [ "NOPASSWD" "NOSETENV" ];
        }
        {
          # Read-only health check.
          command = "/bin/systemctl is-active arena101.service";
          options = [ "NOPASSWD" "NOSETENV" ];
        }
      ];
    }
  ];

  systemd.services."actions.runner.aldoeliacim-Arena101.arena101-prod" = {
    description = "GitHub Actions runner (Arena101, self-hosted, arena101-prod)";
    documentation = [ "https://github.com/aldoeliacim/Arena101" ];
    after = [ "network-online.target" ];
    wants = [ "network-online.target" ];
    # Deliberately NOT wantedBy multi-user.target: the runner is staged but
    # not started until it is registered with GitHub. Enable it at that
    # point with `systemctl enable --now actions.runner.aldoeliacim-Arena101.arena101-prod.service`.
    serviceConfig = {
      Type = "exec";
      User = "arenaprod";
      Group = "users";
      WorkingDirectory = runnerDir;

      # NixOS has no /bin/bash. Put a real bash first on PATH so the
      # runner's own #!/bin/bash scripts and every GitHub Actions step
      # (bash is the default shell) resolve correctly.
      Environment = [
        "PATH=${toolsDir}/rust-1.93.1/bin:${toolsDir}/node-v22.12.0-linux-x64/bin:${toolsDir}/bin:${pkgs.bash}/bin:${pkgs.coreutils}/bin:${pkgs.gnused}/bin:${pkgs.gnugrep}/bin:${pkgs.gnufindutils}/bin:${pkgs.gnutar}/bin:${pkgs.gnugzip}/bin:${pkgs.git}/bin:${pkgs.curl}/bin:${pkgs.rsync}/bin:${pkgs.systemd}/bin:${pkgs.acl}/bin:/run/current-system/sw/bin"
        # .NET needs libicu (ICU 78), OpenSSL 3 and libstdc++ on the loader path.
        "LD_LIBRARY_PATH=${runnerLibPath}"
        # .NET's ICU shim looks up the versioned soname.
        "CLR_ICU_VERSION_OVERRIDE=78"
        # OpenSSL 3 for the runner's TLS; keep the CA bundle resolvable.
        "SSL_CERT_FILE=${pkgs.cacert}/etc/ssl/certs/ca-bundle.crt"
        # The runner must never try to update the system trust store: it
        # would need sudo for a command we do not grant.
        "RUNNER_UPDATE_CA_CERTS="
        "DOTNET_CLI_TELEMETRY_OPTOUT=1"
        "DOTNET_NOLOGO=1"
        "DOTNET_SKIP_FIRST_TIME_EXPERIENCE=1"
      ];

      ExecStart = "${pkgs.bash}/bin/bash ${runnerDir}/run.sh";

      # The runner needs to write its own _work/ and _diag/ trees under its
      # home, and to write the published bundle under /opt/arena101/web.
      ReadWritePaths = [
        runnerHome
        "/opt/arena101/web"
      ];

      Restart = "on-failure";
      RestartSec = 10;
      StartLimitIntervalSec = 300;
      StartLimitBurst = 5;

      StandardOutput = "journal";
      StandardError = "journal";
      SyslogIdentifier = "arena101-runner";
    };
  };

  # One-shot activation: create /bin/systemctl (the workflows hardcode that
  # path) and apply the ACLs that let arenaprod publish the web bundle while
  # keeping arena101's read access to it.
  #
  # These run at activation time, not at build time, because they touch
  # /bin (a runtime directory) and apply ACLs onto a tree that is managed
  # outside Nix.
  system.activationScripts.arena101Runner = {
    text = ''
      # /bin/systemctl: the deploy workflows call `sudo -n /bin/systemctl
      # restart arena101.service`. NixOS ships systemctl only in the systemd
      # store path, and the sudoers rule matches that literal path, so the
      # symlink must exist for the workflow to work. /bin here is a plain
      # directory on this host (not a store symlink), so we can populate it.
      if [ ! -e /bin/systemctl ]; then
        ln -s ${pkgs.systemd}/bin/systemctl /bin/systemctl
      fi

      # The runner's toolchain dir must be world-readable: the runner user
      # cannot read /home/aldo (mode 700), so the pinned rust/node/bun were
      # copied to /opt/arena101-ci-tools.
      chmod -R a+rX ${toolsDir}

      # ACLs: arenaprod publishes the web bundle; arena101 must be able to
      # read what is published. deploy.yml asserts the arena101 read
      # permission with getfacl after publishing, so this must hold.
      #
      # setfacl -R applies to the tree; -d sets the default ACL so newly
      # created files inherit the permission (this is what makes the
      # publish step's `cp -a` produce arena101-readable files).
      for d in /opt/arena101/web /opt/arena101/web/dist; do
        if [ -d "$d" ]; then
          ${pkgs.acl}/bin/setfacl -m u:arenaprod:rwx "$d" 2>/dev/null || true
          ${pkgs.acl}/bin/setfacl -m u:arena101:r-x "$d" 2>/dev/null || true
          ${pkgs.acl}/bin/setfacl -d -m u:arenaprod:rwx "$d" 2>/dev/null || true
          ${pkgs.acl}/bin/setfacl -d -m u:arena101:r-x "$d" 2>/dev/null || true
        fi
      done
    '';
  };
}
