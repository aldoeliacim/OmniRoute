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
# else -- see the sudoers drop-in below.
#
# WHY THIS IS DECLARATIVE (AND NOT A DROPPED-IN FILE)
# ---------------------------------------------------
# huitecoya is NixOS. /etc/systemd/system and /etc/sudoers are read-only
# symlinks into /nix/store: a hand-placed unit file is silently discarded on
# the next rebuild (and on reboot). So the unit, the user and the sudo rule
# are declared here and materialised by nixos-rebuild.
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
  opensslLib = "${pkgs.openssl.out}/lib";
  # libSystem.IO.Compression.Native.so links libz.so.1, and the runner's own
  # configuration pre-flight refuses to start when it cannot resolve it.
  zlibLib = "${pkgs.zlib.out}/lib";

  runnerLibPath = "${icuLib}:${gccLib}:${opensslLib}:${zlibLib}";

  # Pinned CI toolchain, world-readable, copied out of /home/aldo (mode 700,
  # so the runner user cannot read it in place).
  toolsDir = "/opt/arena101-ci-tools";

  # The two commands the runner may run as root. Nothing else.
  #
  # The rule names the literal path the workflows invoke. sudo matches the
  # path as written in the rule, NOT the symlink-resolved target (verified
  # empirically on this host), so /bin/systemctl is the path that has to
  # appear in the rule -- and the activation script below creates that
  # symlink to the pinned systemd store path.
  runnerSudoersText = ''
    # GitHub Actions runner (arenaprod) -- exactly two commands.
    #
    # Nothing here grants access to /etc/arena101.env: the runner must
    # never read the JWT secret.
    #
    # The command must be spelled exactly as invoked: a rule for a symlink
    # path matches invocation through that symlink and does NOT match the
    # resolved target, so /bin/systemctl (not the systemd store path) is
    # what has to be named here.
    arenaprod ALL=(ALL:ALL) NOPASSWD:NOSETENV: /bin/systemctl restart arena101.service, NOPASSWD:NOSETENV: /bin/systemctl is-active arena101.service
  '';

  # Build-time validation: the drop-in is compiled into the store by a
  # derivation that runs visudo on it, so a syntax error fails the BUILD
  # instead of breaking sudo on a live host.
  runnerSudoers = pkgs.runCommand "arena101-prod-runner-sudoers" { } ''
    cat > $out <<'EOF'
    ${runnerSudoersText}
    EOF
    chmod 0440 $out
    ${pkgs.sudo}/sbin/visudo -c -f $out
  '';
in
{
  users.users.arenaprod = {
    isNormalUser = true;
    description = "Arena101 GitHub Actions runner (self-hosted, arena101-prod)";
    # NOT in the `arena101` group on purpose: that group can read
    # /etc/arena101.env (ARENA_JWT_SECRET).
    group = "users";
    # Pinned so the runner's own files (extracted as 1001:1001) keep their
    # ownership across rebuilds.
    uid = 1001;
    home = runnerHome;
    createHome = true;
    # No password: the account is only ever reached via systemd and the two
    # whitelisted sudo commands, never by an interactive login.
    password = "!";
  };

  # The sudo rule lives in its own drop-in so it can be audited and revoked
  # without touching the rest of the sudoers policy. NixOS's sudo module
  # builds /etc/sudoers from `security.sudo.configFile`, so the include
  # directive is appended via extraConfig and the drop-in is installed via
  # environment.etc.
  security.sudo.extraConfig = "@includedir /etc/sudoers.d";

  # The Actions runner's own scripts carry a `#!/bin/bash` shebang and re-exec
  # themselves, so the loader has to find bash at that exact path. NixOS ships
  # /bin/sh but not /bin/bash, and /bin is not managed by environment.etc, so
  # link it the same way NixOS links /bin/sh.
  system.activationScripts.arena101RunnerBash = ''
    mkdir -p /bin
    ln -sfn "${pkgs.bash}/bin/bash" /bin/.bash.tmp
    mv -Tf /bin/.bash.tmp /bin/bash
  '';

  environment.etc."sudoers.d/arena101-prod-runner" = {
    source = runnerSudoers;
    mode = "0440";
  };

  # The runner writes the built web bundle into /opt/arena101/web/dist, then
  # swaps it into place, and the deploy-backend job rsyncs the checkout over
  # /opt/arena101 and rebuilds the gateway binary in place. Both need write
  # access to that tree.
  #
  # The publish step in deploy.yml stages into a SIBLING of the live
  # directory ("${DEST}.incoming.$$"), so the runner needs write on the
  # PARENT (/opt/arena101/web) as well as on the dist subtree, otherwise it
  # cannot create the sibling or rename it over the live dir.
  #
  # nixpkgs has no `security.acl` option, so the ACLs are applied by an
  # activation script. The default ACL on /opt/arena101/web is what makes
  # the publish step's `cp -a` produce arena101-readable files -- deploy.yml
  # asserts exactly that with getfacl.
  #
  # var/ is skipped on purpose: it holds the live SQLite database. The
  # deploy rsync excludes it, so the runner never needs to write there.

  systemd.services."actions.runner.aldoeliacim-Arena101.arena101-prod" = {
    description = "GitHub Actions runner (Arena101, self-hosted, arena101-prod)";
    documentation = [ "https://github.com/aldoeliacim/Arena101" ];
    after = [ "network-online.target" ];
    wants = [ "network-online.target" ];
    # Deliberately NOT wantedBy multi-user.target: the runner is staged but
    # not started until it is registered with GitHub. Enable it at that
    # point with:
    #   systemctl enable --now actions.runner.aldoeliacim-Arena101.arena101-prod.service
    serviceConfig = {
      Type = "exec";
      User = "arenaprod";
      Group = "users";
      WorkingDirectory = runnerDir;

      # NixOS has no /bin/bash. Put a real bash first on PATH so the
      # runner's own #!/bin/bash scripts and every GitHub Actions step
      # (bash is the default shell) resolve correctly. gcc is there because
      # the deploy-backend job builds the Rust gateway from source and
      # needs a linker.
      Environment = [
        # /run/wrappers/bin comes FIRST because it holds the setuid sudo.
        # The plain sudo in /run/current-system/sw/bin is not setuid on this
        # host, and the deploy's `sudo -n /bin/systemctl restart` failed with
        # "sudo: ... must be owned by uid 0 and have the setuid bit set" when
        # it resolved that one instead.
        "PATH=${toolsDir}/rust-1.93.1/bin:${toolsDir}/node-v22.12.0-linux-x64/bin:${toolsDir}/bin:/run/wrappers/bin:${pkgs.bash}/bin:${pkgs.gcc}/bin:${pkgs.coreutils}/bin:${pkgs.gnused}/bin:${pkgs.gnugrep}/bin:${pkgs.findutils}/bin:${pkgs.gnutar}/bin:${pkgs.gzip}/bin:${pkgs.git}/bin:${pkgs.curl}/bin:${pkgs.rsync}/bin:${pkgs.systemd}/bin:${pkgs.acl}/bin:${pkgs.cacert}/bin:/run/current-system/sw/bin"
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
      # home, and to write the checkout and published bundle under
      # /opt/arena101.
      ReadWritePaths = [
        runnerHome
        "/opt/arena101"
      ];

      # Hardening. The runner only needs its own home, the app tree and
      # outbound network (to talk to GitHub and fetch deps).
      #
      # ProtectSystem=strict makes the whole filesystem read-only except
      # the ReadWritePaths above, so a compromised step cannot modify
      # /nix/store, /etc or the system binaries.
      ProtectSystem = "strict";
      # ProtectHome=read-only keeps the runner out of the rest of /home
      # (notably /home/aldo, mode 700, which holds the pinned toolchain
      # sources and other private material). Its own home is re-opened for
      # writing by ReadWritePaths.
      ProtectHome = "read-only";
      PrivateTmp = true;
      ProtectKernelTunables = true;
      ProtectKernelModules = true;
      ProtectControlGroups = true;
      RestrictSUIDSGID = true;
      LockPersonality = true;
      # NOTE: NoNewPrivileges is deliberately NOT set. The runner needs
      # `sudo -n /bin/systemctl restart arena101.service`, and sudo
      # escalates via the setuid bit -- NoNewPrivileges makes setuid
      # binaries stop granting privileges, which would break the restart
      # step in the deploy-backend job.
      # RestrictSUIDSGID only denies CREATING suid/sgid files; it does not
      # stop the runner from USING the setuid sudo binary.

      Restart = "on-failure";
      RestartSec = 10;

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

      # The runner's home and its extracted binaries belong to arenaprod.
      if [ -d ${runnerHome} ]; then
        chown -R arenaprod:users ${runnerHome} 2>/dev/null || true
      fi

      # ACLs.
      #
      # arenaprod publishes the web bundle and rebuilds the gateway in place;
      # arena101 must be able to read what is published. deploy.yml asserts
      # the arena101 read permission with getfacl after publishing, so the
      # default ACL (d:) on /opt/arena101/web must exist: it is inherited by
      # the files the publish step's `cp -a` creates.
      #
      # var/ is excluded: it holds the live SQLite database and the deploy
      # rsync excludes it, so the runner never writes there.
      #
      # The ACLs are applied by NUMERIC uid, not by name. NixOS creates
      # users from tmpfiles during activation, which can run AFTER these
      # activation snippets -- a name-based `setfacl -m u:arenaprod:...`
      # then fails silently and the runner cannot publish. Uids are stable
      # and pinned in users.users.arenaprod below.
      setfacl_bin=${pkgs.acl}/bin/setfacl
      for d in /opt/arena101 /opt/arena101/web /opt/arena101/web/dist; do
        if [ -d "$d" ]; then
          $setfacl_bin -m u:1001:rwx "$d" 2>/dev/null || true
          $setfacl_bin -m u:983:r-x "$d" 2>/dev/null || true
          $setfacl_bin -d -m u:1001:rwx "$d" 2>/dev/null || true
          $setfacl_bin -d -m u:983:r-x "$d" 2>/dev/null || true
        fi
      done
      if [ -d /opt/arena101 ]; then
        find /opt/arena101 -path /opt/arena101/var -prune -o -print0 \
          | xargs -0 -r $setfacl_bin -m u:1001:rwx 2>/dev/null || true
      fi

      # The tree was provisioned by the retired PVE host and is still owned by
      # its uid 1004, which no longer resolves to a user. The deploy sync runs
      # as arenaprod (1001) and rsync -t cannot set mtimes on files it does
      # not own, so every directory came back "failed to set times ... Operation
      # not permitted" and the deploy exited 23. Take ownership of the tree the
      # runner actually syncs into and builds in.
      #
      # `var` is split, and each half belongs to the account that uses it:
      #   var/build        a build cache -- tsc writes declarations there and
      #                    cargo writes artifacts there, so it belongs to the
      #                    runner that runs the build. Leaving it with the
      #                    service account made `tsc -b` fail with EACCES
      #                    on var/build/tsc.
      #   var/arena101.db  the live SQLite database. It belongs to the service
      #                    account (983:977) that opens it through
      #                    /etc/arena101.env, AND SO DOES THE var DIRECTORY
      #                    ITSELF: SQLite has to create arena101.db-wal and
      #                    arena101.db-shm next to the database, and it
      #                    cannot if it cannot write the directory. Sweeping
      #                    var into the runner's ownership made every guest
      #                    login fail with "attempt to write a readonly
      #                    database" (code 1544).
      if [ -d /opt/arena101 ]; then
        chown -R 1001:users /opt/arena101 2>/dev/null || true
      fi
      if [ -d /opt/arena101/var ]; then
        chown 983:977 /opt/arena101/var 2>/dev/null || true
        chmod 775 /opt/arena101/var 2>/dev/null || true
      fi
      if [ -d /opt/arena101/var/build ]; then
        chown -R 1001:users /opt/arena101/var/build 2>/dev/null || true
        chmod -R u+rwX,go+rX /opt/arena101/var/build 2>/dev/null || true
      fi
      if [ -f /opt/arena101/var/arena101.db ]; then
        chown 983:977 /opt/arena101/var/arena101.db 2>/dev/null || true
        chmod 664 /opt/arena101/var/arena101.db 2>/dev/null || true
      fi
    '';
  };
}
