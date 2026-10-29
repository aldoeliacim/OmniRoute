{
  config,
  lib,
  pkgs,
  ...
}:
let
  cfg = config.services.omniroute;
  state = cfg.stateDirectory;
  cache = "/var/cache/omniroute/route-cache";
  actionKeyCheck = pkgs.writeText "check-next-action-key.cjs" (
    builtins.readFile ./check-next-action-key.cjs
  );
  previewCheck = pkgs.writeText "check-next-preview.cjs" (builtins.readFile ./check-next-preview.cjs);
  previewReference = pkgs.runCommand "omniroute-public-prerender-manifest.json" { } ''
    cp ${cfg.package}/dist/.build/next/prerender-manifest.json "$out"
  '';
  firewall = config.networking.firewall;
  privateInterfaces = [
    "lo"
    "tailscale0"
  ];
  permitsPort =
    rule:
    builtins.elem cfg.port rule.allowedTCPPorts
    || lib.any (range: range.from <= cfg.port && cfg.port <= range.to) rule.allowedTCPPortRanges;
  publicInterfaceRules = lib.filter (entry: !(builtins.elem entry.name privateInterfaces)) (
    lib.mapAttrsToList (name: value: { inherit name value; }) firewall.interfaces
  );
in
{
  options.services.omniroute = {
    enable = lib.mkEnableOption "OmniRoute AI proxy router";
    package = lib.mkOption {
      type = lib.types.nullOr lib.types.package;
      default = null;
      description = "Immutable OmniRoute package; required when enabled.";
    };
    releaseNarHash = lib.mkOption {
      type = lib.types.str;
      default = "";
      description = "Pinned runtime input hash bound to the migration receipt.";
    };
    port = lib.mkOption {
      type = lib.types.port;
      default = 20128;
    };
    stateDirectory = lib.mkOption {
      type = lib.types.str;
      default = "/var/lib/omniroute";
    };
    environmentFile = lib.mkOption {
      type = lib.types.str;
      default = "/etc/omniroute/environment";
      description = "Root-managed runtime environment file outside the Nix store.";
    };
    openFirewall = lib.mkOption {
      type = lib.types.bool;
      default = false;
      description = "Intentionally unsupported: OmniRoute must remain firewall-restricted.";
    };
  };
  config = lib.mkIf cfg.enable {
    assertions = [
      {
        assertion = cfg.package != null;
        message = "services.omniroute.package must be set";
      }
      {
        assertion = builtins.match "sha256-[A-Za-z0-9+/]{43}=" cfg.releaseNarHash != null;
        message = "services.omniroute.releaseNarHash must be an SRI SHA-256";
      }
      {
        assertion = lib.hasPrefix "/" state && state != "/";
        message = "services.omniroute.stateDirectory must be an absolute non-root path";
      }
      {
        assertion =
          lib.hasPrefix "/" cfg.environmentFile && !(lib.hasPrefix "/nix/store/" cfg.environmentFile);
        message = "OmniRoute environment file must be an absolute path outside the Nix store";
      }
      {
        assertion = !cfg.openFirewall;
        message = "OmniRoute public firewall exposure is forbidden; tailscale0 is already trusted by the host";
      }
      {
        assertion =
          firewall.enable
          && !(permitsPort firewall)
          && lib.all (name: builtins.elem name privateInterfaces) firewall.trustedInterfaces
          && lib.all (entry: !(permitsPort entry.value)) publicInterfaceRules;
        message = "OmniRoute port must be restricted to loopback and tailscale";
      }
    ];
    users.groups.omniroute = { };
    users.users.omniroute = {
      isSystemUser = true;
      group = "omniroute";
      home = state;
    };
    environment.systemPackages = [
      (pkgs.writeShellApplication {
        name = "omniroute-provision-next";
        runtimeInputs = [ pkgs.python3 ];
        text = ''exec python3 ${./omniroute-provision-private-next-20261029.py} "$@"'';
      })
    ];
    systemd.tmpfiles.rules = [
      "d ${state} 0700 omniroute omniroute -"
      "d /var/cache/omniroute 0700 omniroute omniroute -"
      "d ${cache} 0700 omniroute omniroute -"
      "d /var/backups/omniroute 0700 omniroute omniroute -"
    ];
    systemd.services.omniroute-backup = {
      description = "WAL-consistent OmniRoute database backup";
      serviceConfig = {
        Type = "oneshot";
        User = "omniroute";
        Group = "omniroute";
        UMask = "0077";
        TimeoutStartSec = "10min";
        ExecStart = "${pkgs.python3}/bin/python3 ${./omniroute-backup.py} ${state} /var/backups/omniroute";
      };
    };
    systemd.timers.omniroute-backup = {
      wantedBy = [ "timers.target" ];
      timerConfig = {
        OnCalendar = "*-*-* 03:20:00";
        Persistent = true;
      };
    };
    systemd.services.omniroute = {
      description = "OmniRoute AI proxy router";
      wantedBy = [ "multi-user.target" ];
      wants = [ "network-online.target" ];
      after = [ "network-online.target" ];
      unitConfig.ConditionPathExists = "/etc/omniroute/writer-enabled";
      path = [
        pkgs.nodejs_24
        pkgs.systemd
        pkgs.coreutils
      ];
      serviceConfig = {
        Type = "notify";
        NotifyAccess = "all";
        User = "omniroute";
        Group = "omniroute";
        UMask = "0077";
        WorkingDirectory = cfg.package;
        EnvironmentFile = cfg.environmentFile;
        Environment = [
          "HOME=${state}"
          "DATA_DIR=${state}"
          "OMNIROUTE_SERVER_HOST=0.0.0.0"
          "OMNIROUTE_READY_TIMEOUT_MS=300000"
          "DB_HEALTHCHECK_STARTUP_DEFERRED_ENABLED=true"
          "OMNIROUTE_DISABLE_CONVERSATION_TRACKING=true"
          "PROVIDER_SAFETY_STOPS_TERMINAL=true"
          "OMNIROUTE_PRESSURE_SELF_RESTART=true"
          "OMNIROUTE_PRESSURE_SELF_RESTART_AFTER_MS=30000"
        ];
        ExecStartPre = [
          "${pkgs.python3}/bin/python3 ${./check-migrated-state.py} ${state} /etc/omniroute/migration-receipt.json ${cfg.releaseNarHash}"
          "${pkgs.nodejs_24}/bin/node ${actionKeyCheck} ${cfg.package}/dist/.build/next/server/server-reference-manifest.json"
          "${pkgs.nodejs_24}/bin/node ${previewCheck} ${previewReference} ${cfg.package}/dist/.build/next/prerender-manifest.json"
        ];
        ExecStart = "${pkgs.nodejs_24}/bin/node ${cfg.package}/bin/omniroute.mjs serve --no-open --port ${toString cfg.port}";
        BindPaths = [ "${cache}:${cfg.package}/dist/.build/next/server/route-cache" ];
        BindReadOnlyPaths = [
          "/etc/omniroute/prerender-manifest.json:${cfg.package}/dist/.build/next/prerender-manifest.json"
        ];
        Restart = "on-failure";
        RestartSec = "5s";
        TimeoutStartSec = "300s";
        TimeoutStopSec = "60s";
        WatchdogSec = "0";
        NoNewPrivileges = true;
        PrivateTmp = true;
        PrivateDevices = true;
        ProtectSystem = "strict";
        ProtectHome = true;
        ProtectKernelTunables = true;
        ProtectKernelModules = true;
        ProtectControlGroups = true;
        RestrictSUIDSGID = true;
        LockPersonality = true;
        MemoryDenyWriteExecute = false;
        ReadWritePaths = [
          state
          cache
        ];
        LimitNOFILE = 65536;
        TasksMax = 4096;
      };
    };
  };
}
