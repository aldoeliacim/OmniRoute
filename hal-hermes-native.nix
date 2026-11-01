{
  config,
  lib,
  pkgs,
  halNativeRuntime,
  ...
}:
let
  cfg = config.services.halHermesNative;
  runtime = "${halNativeRuntime}";
  hermesCli = pkgs.runCommand "hermes-cli" { } ''
    mkdir -p $out/bin
    ln -s ${runtime}/bin/hermes $out/bin/hermes
  '';
  common = {
    HOME = "/home/hal";
    HERMES_HOME = "/home/hal/.hermes";
    PATH = lib.mkForce "/home/hal/.hermes/bin-guard:${runtime}/bin:/home/hal/.local/bin:/home/hal/bin:/run/current-system/sw/bin:/usr/bin:/bin";
    HERMES_MEDIA_ALLOW_DIRS = "/home/hal/.hermes/media:/home/hal/.hermes/media_cache:/home/hal/.hermes/screenshots:/tmp/hermes-results";
    HERMES_COPILOT_ACP_COMMAND = "/home/hal/.hermes/acp-fallback/claude-acp-run.sh";
    MNEMOSYNE_PERSONA_ENABLED = "true";
    MNEMOSYNE_BUSY_TIMEOUT_MS = "30000";
    QEMU_LD_PREFIX = "/home/hal/.local/share/arm64-compat";
    XDG_RUNTIME_DIR = "/run/user/1002";
    DBUS_SESSION_BUS_ADDRESS = "unix:path=/run/user/1002/bus";
  };
  service = {
    User = "hal";
    Group = "hal";
    WorkingDirectory = "/home/hal/.hermes";
    Restart = "always";
    RestartSec = 5;
    UMask = "0077";
    # Legacy user scripts use /usr/bin/python3 and /bin/bash.
    BindReadOnlyPaths = [
      "/run/current-system/sw/bin:/usr/bin"
      "/run/current-system/sw/bin/bash:/bin/bash"
    ];
  };
in
{
  options.services.halHermesNative = {
    enable = lib.mkEnableOption "HAL Hermes gateway";
    home = lib.mkOption {
      type = lib.types.path;
      default = "/home/hal";
    };
    hermesHome = lib.mkOption {
      type = lib.types.path;
      default = "/home/hal/.hermes";
    };
  };
  config = lib.mkIf cfg.enable {
    users.users.hal.linger = true;
    environment.systemPackages = with pkgs; [
      hermesCli
      ripgrep
      uv
      bun
      gitleaks
      himalaya
      stripe-cli
      gh
      rclone
    ];
    virtualisation.oci-containers.backend = lib.mkDefault "docker";
    virtualisation.oci-containers.containers.hermes-searxng = {
      image = "searxng/searxng:2026.9.11-ffe96f8a6";
      ports = [ "127.0.0.1:8888:8080" ];
      volumes = [ "/home/hal/.hermes/services/searxng:/etc/searxng" ];
      environment = {
        SEARXNG_BASE_URL = "http://127.0.0.1:8888/";
      };
    };
    systemd.services.hermes-verify-model-pins = {
      description = "Verify Hermes model pins";
      environment = common;
      serviceConfig = {
        Type = "oneshot";
        User = "hal";
        Group = "hal";
        ExecStart = "${runtime}/bin/python /home/hal/.local/bin/hermes-verify-model-pins";
        WorkingDirectory = "/home/hal/.hermes";
      };
    };
    systemd.timers.hermes-verify-model-pins = {
      wantedBy = [ "timers.target" ];
      timerConfig = {
        OnCalendar = "*-*-* 03:40:00";
        RandomizedDelaySec = "10m";
        Persistent = true;
      };
    };
    systemd.services.hermes-disk-maintenance = {
      description = "Bounded Hermes disk maintenance";
      environment = common;
      serviceConfig = {
        Type = "oneshot";
        User = "hal";
        Group = "hal";
        ExecStart = "${runtime}/bin/python /home/hal/.local/bin/hermes-disk-maintenance";
        WorkingDirectory = "/home/hal";
        Nice = 19;
        IOSchedulingClass = "idle";
        CPUQuota = "10%";
        MemoryMax = "128M";
        TasksMax = 64;
        TimeoutStartSec = "90s";
        NoNewPrivileges = true;
        ProtectSystem = "full";
        ProtectHome = "read-only";
        ReadWritePaths = [ "/home/hal/.local/state/hermes/disk-maintenance" ];
        PrivateTmp = true;
        RestrictAddressFamilies = [ "AF_UNIX" ];
        UMask = "0077";
      };
    };
    systemd.timers.hermes-disk-maintenance = {
      wantedBy = [ "timers.target" ];
      timerConfig = {
        OnCalendar = "Sun *-*-* 04:15:00 UTC";
        RandomizedDelaySec = "15m";
        Persistent = true;
      };
    };
    assertions = [
      {
        assertion = config.users.users.hal.uid == 1002;
        message = "HAL requires dedicated UID 1002";
      }
    ];
    system.extraDependencies = [ halNativeRuntime ];
    systemd.tmpfiles.rules = [ "d /tmp/hermes-results 0700 hal hal -" ];
    systemd.services.hermes-gateway = {
      aliases = [ "hal-hermes-native.service" ];
      description = "HAL Hermes gateway";
      after = [
        "network-online.target"
        "camofox.service"
      ];
      wants = [
        "network-online.target"
        "camofox.service"
      ];
      wantedBy = [ "multi-user.target" ];
      environment = common;
      serviceConfig = service // {
        ExecStart = "${runtime}/bin/python -m hermes_cli.main gateway run";
        ExecReload = "${pkgs.coreutils}/bin/kill -USR1 $MAINPID";
        ExecStop = "-${runtime}/bin/python -m gateway.systemd_stop_mark";
        KillMode = "mixed";
        TimeoutStopSec = 90;
        RestartForceExitStatus = [ 75 ];
        SuccessExitStatus = [ 75 ];
        RestartPreventExitStatus = [ 78 ];
        MemoryHigh = "infinity";
        MemoryMax = "14G";
        MemorySwapMax = "2G";
      };
    };
    systemd.services.hermes-remote-dashboard = {
      # This process owns live chat workers. Apply runtime changes on a
      # controlled restart after those sessions finish.
      restartIfChanged = false;
      description = "Hermes remote dashboard";
      after = [ "network-online.target" ];
      wantedBy = [ "multi-user.target" ];
      environment = common;
      serviceConfig = service // {
        EnvironmentFile = "/home/hal/.hermes/remote-dashboard/dashboard-token.env";
        ExecStart = "${runtime}/bin/python -m hermes_cli.main dashboard --host 127.0.0.1 --port 9120 --insecure --no-open --skip-build";
      };
    };
    systemd.services.mnemosyne-dashboard = {
      description = "Mnemosyne memory dashboard";
      after = [ "network-online.target" ];
      wantedBy = [ "multi-user.target" ];
      environment = common;
      serviceConfig = service // {
        ExecStart = "${runtime}/bin/python /home/hal/.hermes/plugins/mnemosyne-dashboard/server.py";
      };
    };
    systemd.services.camofox = {
      description = "Hermes Camofox browser";
      after = [ "network-online.target" ];
      wantedBy = [ "multi-user.target" ];
      environment = common // {
        CAMOFOX_PORT = "9377";
        LD_LIBRARY_PATH =
          "/home/hal/.cache/camoufox:"
          + lib.makeLibraryPath (
            with pkgs;
            [
              gtk3
              alsa-lib
              nss
              nspr
              dbus
              stdenv.cc.cc.lib
              libGL
              xorg.libX11
              xorg.libXcomposite
              xorg.libXdamage
              xorg.libXext
              xorg.libXfixes
              xorg.libXrandr
              xorg.libXrender
              xorg.libXcursor
              xorg.libXi
              xorg.libxcb
            ]
          );
      };
      serviceConfig = service // {
        WorkingDirectory = "/home/hal/.hermes/camofox-browser";
        ExecStart = "${pkgs.nodejs_24}/bin/node /home/hal/.hermes/camofox-browser/node_modules/camofox-browser/dist/src/server.js";
      };
    };
  };
}
