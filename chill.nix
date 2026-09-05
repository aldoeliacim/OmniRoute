# Chill media stack — native. Ported from CT102 (dionysus) 2026-08-24.
# State restored from the CT102 image; media on /chill, downloads on
# /downloads — same paths the container used via mp0/mp1, so every DB's
# absolute paths keep working unchanged.
{ pkgs, ... }: {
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
    port = 5055;
    openFirewall = true;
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
  systemd.services.unpackerr = {
    wantedBy = [ "multi-user.target" ];
    after = [ "network.target" ];
    serviceConfig = {
      ExecStart = "${pkgs.unpackerr}/bin/unpackerr -c /etc/unpackerr/unpackerr.conf";
      Restart = "on-failure";
    };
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
