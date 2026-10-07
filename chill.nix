# Chill media stack — native. Ported from CT102 (dionysus) 2026-08-24.
# State restored from the CT102 image; media on /chill, downloads on
# /downloads — same paths the container used via mp0/mp1, so every DB's
# absolute paths keep working unchanged.
{ pkgs, lib, ... }:
let
  importRemux = import ./chill-automation/remux/package.nix { inherit pkgs lib; };
in
{
  # ── media core (all nixpkgs modules) ─────────────────────────────────────
  services.jellyfin = {
    enable = true;
    openFirewall = true;
    # /var/lib/jellyfin restored from CT102 (20G: DB, metadata, artwork).
  };

  services = {
    radarr.enable = true;

    sonarr.enable = true;

    prowlarr.enable = true;

    bazarr.enable = true;
  };

  services.seerr = {
    # nixpkgs ships this as the seerr fork (pkg name seerr-3.4.1) under the
    # jellyseerr module name. State dir /var/lib/jellyseerr — CT102's
    # /var/lib/seerr is restored there.
    enable = true;
    # Exact-match patch + real handler regressions fail the build on source drift.
    package = pkgs.seerr.overrideAttrs (old: {
      postInstall = (old.postInstall or "") + ''
        ${pkgs.python3}/bin/python3 ${./chill-automation/contracts/patch_seerr_routes.py} "$out/share/dist/routes/settings/index.js"
        SEERR_ROUTES_SOURCE="$out/share/dist/routes/settings/index.js" ${pkgs.nodejs}/bin/node --test ${./chill-automation/contracts/test_seerr_routes.cjs}
      '';
    });
    port = 5055;
    openFirewall = true;
  };

  # Three timers that lived in /etc/systemd on dionysus and so were dropped by
  # the port. Their scripts under /opt/chill came across; the schedules did
  # not. Each one has a concrete consequence when it stops:
  #   downloads-gc  - /downloads hit 100% on 2026-08-22 and every download
  #                   failed silently. Evicts already-imported torrents.
  #   livetv-mx     - refreshes the MX EPG + stream failover; without it the
  #                   guide froze at 2026-08-23.
  #   latino-gate   - scans new imports for a Spanish track and writes a
  #                   spool. The Claude Code cron "Guardia audio latino" only
  #                   DRAINS that spool, so with no scanner it reported
  #                   "nothing new" for 12 days.
  systemd.services = {
    radarr.serviceConfig.UMask = lib.mkForce "0002";
    sonarr.serviceConfig.UMask = lib.mkForce "0002";
    bazarr.serviceConfig.UMask = lib.mkForce "0002";
    qbittorrent.serviceConfig = {
      UMask = lib.mkForce "0002";
      # serverConfig overwrites the whole profile, including credentials. Merge
      # only owned safety/staging fields before startup instead.
      ExecStartPre = "${pkgs.python3}/bin/python3 ${./chill-automation/contracts/qbt_policy.py} /var/lib/qbittorrent/qBittorrent/config/qBittorrent.conf";
    };
    unpackerr = {
      wantedBy = [ "multi-user.target" ];
      after = [ "network.target" ];
      serviceConfig = {
        ExecStart = "${pkgs.unpackerr}/bin/unpackerr -c /etc/unpackerr/unpackerr.conf";
        Restart = "on-failure";
      };
    };
    chill-downloads-gc = {
      description = "Chill /downloads garbage collector (evict already-imported torrents)";
      after = [ "qbittorrent.service" ];
      path = [ pkgs.findutils ];
      serviceConfig = {
        Type = "oneshot";
        Nice = 10;
        StateDirectory = "chill-downloads-gc";
        StateDirectoryMode = "0700";
        UMask = "0077";
        TimeoutStartSec = 1800;
        NoNewPrivileges = true;
        ProtectSystem = "strict";
        ProtectHome = true;
        # Planning remains automatic. Destructive execution needs exclusive
        # writers; qBt offers no conditional-delete transaction (see runbook).
        ExecStart = "${pkgs.python3}/bin/python3 ${./chill-automation/gc}/chill_downloads_gc.py";
      };
    };
    chill-livetv-mx = {
      description = "Chill - refresca Live TV MX (EPG + failover de streams)";
      after = [
        "network-online.target"
        "jellyfin.service"
      ];
      wants = [ "network-online.target" ];
      path = [
        pkgs.ffmpeg-full
        pkgs.findutils
      ];
      serviceConfig = {
        Type = "oneshot";
        Nice = 10;
        TimeoutStartSec = 900;
        WorkingDirectory = "/opt/chill/livetv";
        ExecStart = "${pkgs.python3}/bin/python3 /opt/chill/livetv/chill_livetv_mx.py";
      };
    };
    chill-latino-gate = {
      description = "Chill - guardia de audio latino (avisa si entro contenido sin pista en espanol)";
      after = [
        "network-online.target"
        "sonarr.service"
        "radarr.service"
      ];
      wants = [ "network-online.target" ];
      path = [
        pkgs.ffmpeg-full
        pkgs.findutils
      ];
      serviceConfig = {
        Type = "oneshot";
        Nice = 15;
        IOSchedulingClass = "idle";
        TimeoutStartSec = 3600;
        StateDirectory = "chill-latino-gate";
        StateDirectoryMode = "0700";
        UMask = "0077";
        NoNewPrivileges = true;
        ProtectSystem = "strict";
        ProtectHome = true;
        ReadWritePaths = [ "/chill/.latino-backfill" ];
        ExecStart = "${pkgs.python3}/bin/python3 ${./chill-automation/monitor}/payloads/chill_latino_gate.py scan --max-files 400 --spool /var/lib/chill-latino-gate/spool.txt --queue /chill/.latino-backfill/queue.jsonl";
      };
    };
  };
  systemd.tmpfiles.rules = [
    # Restored staging directories can retain unmapped container IDs. Repair
    # only these two directories; setgid shares new downloads with the arrs.
    "d /downloads/qbt 2770 qbittorrent chill -"
    "d /downloads/qbt/incomplete 2770 qbittorrent chill -"
    # Radarr and Sonarr each keep a recycle bin under one shared root. Sonarr
    # created shows/ itself; movies/ never existed, so Radarr's daily cleanup
    # threw DirectoryNotFoundException and its health check reported it as
    # unwritable. Setgid keeps both arrs in the chill group.
    "d /chill/recycling-bin/movies 2775 radarr chill -"
    # Compatibility paths resolve to the same live configs read by the daemons.
    "L+ /var/lib/radarr/config.xml - - - - /var/lib/radarr/.config/Radarr/config.xml"
    "L+ /var/lib/sonarr/config.xml - - - - /var/lib/sonarr/.config/NzbDrone/config.xml"
    "L+ /usr/local/bin/chill_health_probe.py - - - - ${./chill-automation/monitor}/payloads/chill_health_probe.py"
    # Stable *arr notification paths backed by Nix-store closures. The shell
    # closure owns every runtime command, so Radarr/Sonarr's restricted PATH
    # cannot recreate the post-migration /bin/bash/tooling failure.
    "L+ /usr/local/bin/chill-import-remux.sh - - - - ${importRemux.hook}/bin/chill-import-remux.sh"
    "L+ /usr/local/bin/fixseek.py - - - - ${importRemux.fixseek}/bin/fixseek.py"
    "L+ /opt/chill/latino-gate/chill_latino_gate.py - - - - ${./chill-automation/monitor}/payloads/chill_latino_gate.py"
    "L+ /usr/local/bin/chill_io_gate.py - - - - ${./chill-automation/io}/chill_io_gate.py"
    "L+ /opt/chill/downloads-gc/chill_downloads_gc.py - - - - ${./chill-automation/gc}/chill_downloads_gc.py"
  ];
  systemd.timers = {
    chill-downloads-gc = {
      wantedBy = [ "timers.target" ];
      timerConfig = {
        OnCalendar = "daily";
        Persistent = true;
      };
    };
    chill-livetv-mx = {
      wantedBy = [ "timers.target" ];
      timerConfig = {
        OnCalendar = "*-*-* 05:40:00";
        Persistent = true;
      };
    };
    chill-latino-gate = {
      wantedBy = [ "timers.target" ];
      timerConfig = {
        OnCalendar = "*-*-* 06:20:00";
        Persistent = true;
      };
    };
  };

  # recyclarr: dropped in the CT102 port (its timer lived in /etc/systemd on
  # dionysus, not in a package). Same config as before — only safe negative
  # scores on the Chill profile so nothing penalises Latino x265 releases.
  # api_key._secret -> the module stages each file via LoadCredential and
  # substitutes it at start, so the key never lands in the nix store.
  services.recyclarr = {
    enable = true;
    schedule = "*-*-* 05:00:00";
    configuration = {
      radarr.chill-radarr = {
        base_url = "http://127.0.0.1:7878";
        api_key._secret = "/etc/recyclarr-secrets/radarr-api_key";
        delete_old_custom_formats = false;
        quality_definition.type = "movie";
        custom_formats = [
          {
            # BR-DISK, LQ, 3D. Deliberately NOT x265/HEVC: much Latino
            # content is 1080p x265 and a penalty there would starve it.
            trash_ids = [
              "ed38b889b31be83fda192888e2286d83"
              "90a6f9a284dff5103f6346090e6280c8"
              "b8cd450cbfa689c0259a01d9e29ba3d6"
            ];
            assign_scores_to = [
              {
                name = "Chill";
                score = -10000;
              }
            ];
          }
        ];
      };
      sonarr.chill-sonarr = {
        base_url = "http://127.0.0.1:8989";
        api_key._secret = "/etc/recyclarr-secrets/sonarr-api_key";
        delete_old_custom_formats = false;
        quality_definition.type = "series";
        custom_formats = [
          {
            # LQ (Release Title) only. BR-DISK/Tier ids mapped wrong for
            # Sonarr and x265 is off-limits for the same reason as above.
            trash_ids = [ "9c11cd3f07101cdba90a2d81cf0e56b4" ];
            assign_scores_to = [
              {
                name = "Chill";
                score = -10000;
              }
            ];
          }
        ];
      };
    };
  };
  services.qbittorrent = {
    enable = true;
    webuiPort = 8080;
    openFirewall = true;
    profileDir = "/var/lib/qbittorrent";
  };

  # unpackerr + flaresolverr: nixpkgs has both packages; flaresolverr has a
  # module, unpackerr gets a plain unit against the ported config.
  services.flaresolverr = {
    enable = true;
    port = 8191;
  };

  # Media group: every service that reads/writes /chill needs group access
  # exactly like the container's shared-gid arrangement.
  users.groups.chill.members = [
    "jellyfin"
    "radarr"
    "sonarr"
    "bazarr"
    "qbittorrent"
    "aldo"
  ];

  # GPU transcode: native = just the device, no passthrough. Jellyfin's
  # systemd unit gets render access via the module's SupplementaryGroups.
  hardware.graphics = {
    enable = true;
    extraPackages = with pkgs; [
      intel-media-driver
      vpl-gpu-rt
    ];
  };
  users.users.jellyfin.extraGroups = [
    "video"
    "render"
  ];
}
