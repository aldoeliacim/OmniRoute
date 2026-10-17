{ config, pkgs, ... }:
let
  guard = config.systemd.services.xe-gpu-watchdog.serviceConfig;
in
{
  # Contain the known GPU fault; restoring acceleration needs operator validation.
  # The sandbox, not a promise in a shell script, denies host reboot mechanisms.
  assertions = [
    {
      assertion =
        guard.User == "jellyfin"
        && guard.CapabilityBoundingSet == [ "CAP_SYSLOG" ]
        && guard.AmbientCapabilities == [ "CAP_SYSLOG" ]
        && guard.RestrictAddressFamilies == [ "AF_INET" ]
        && guard.SystemCallFilter == [ "~@reboot" ]
        && guard.NoNewPrivileges
        && guard.ProtectSystem == "strict"
        && guard.ProtectKernelTunables
        && guard.PrivateDevices;
      message = "GPU failover must be unable to reboot the host or control GPU devices";
    }
  ];

  systemd.services.xe-gpu-watchdog = {
    description = "Contain Arc B580 failure with verified Jellyfin CPU failover";
    after = [ "jellyfin.service" ];
    serviceConfig = {
      Type = "oneshot";
      User = "jellyfin";
      ExecStart = "${pkgs.python3}/bin/python3 ${./chill-automation/gpu/gpu_failover.py} --dmesg ${pkgs.util-linux}/bin/dmesg";
      StateDirectory = "chill-gpu-failover";
      StateDirectoryMode = "0700";
      UMask = "0077";
      TimeoutStartSec = "20s";
      TimeoutStopSec = "2s";
      MemoryMax = "128M";
      NoNewPrivileges = true;
      PrivateDevices = true;
      ProtectSystem = "strict";
      ProtectHome = true;
      ProtectKernelTunables = true;
      ProtectKernelModules = true;
      ProtectControlGroups = true;
      RestrictSUIDSGID = true;
      LockPersonality = true;
      CapabilityBoundingSet = [ "CAP_SYSLOG" ];
      AmbientCapabilities = [ "CAP_SYSLOG" ];
      RestrictAddressFamilies = [ "AF_INET" ];
      IPAddressDeny = [ "any" ];
      IPAddressAllow = [ "localhost" ];
      SystemCallFilter = [ "~@reboot" ];
      SystemCallErrorNumber = "EPERM";
    };
  };

  systemd.timers.xe-gpu-watchdog = {
    wantedBy = [ "timers.target" ];
    timerConfig = {
      OnBootSec = "3min";
      OnUnitActiveSec = "60s";
      AccuracySec = "10s";
    };
  };
}
