# Chill media stack — native. Ported from CT102 (dionysus) 2026-08-24.
# State restored from the CT102 image; media on /chill, downloads on
# /downloads — same paths the container used via mp0/mp1, so every DB's
# absolute paths keep working unchanged.
{ config, pkgs, lib, ... }:
{
  # ── media core (all nixpkgs modules) ─────────────────────────────────────
  services.jellyfin = {
    enable = true;
    openFirewall = true;
    # /var/lib/jellyfin restored from CT102 (20G: DB, metadata, artwork).
  };

  services.radarr.enable = true;
  services.sonarr.enable = true;
  services.prowlarr.enable = true;
  services.bazarr.enable = true;

  services.seerr = {
    # nixpkgs ships this as the seerr fork (pkg name seerr-3.4.1) under the
    # jellyseerr module name. State dir /var/lib/jellyseerr — CT102's
    # /var/lib/seerr is restored there.
    enable = true;
    port = 5055;
    openFirewall = true;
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

  # ── immich (was CT100 "cloud") ──────────────────────────────────────────
  services.immich = {
    enable = true;
    port = 2283;
    openFirewall = true;
  };

  # Media group: every service that reads/writes /chill needs group access
  # exactly like the container's shared-gid arrangement.
  users.groups.chill.members = [
    "jellyfin" "radarr" "sonarr" "bazarr" "qbittorrent" "aldo"
  ];

  # GPU transcode: native = just the device, no passthrough. Jellyfin's
  # systemd unit gets render access via the module's SupplementaryGroups.
  hardware.graphics = {
    enable = true;
    extraPackages = with pkgs; [ intel-media-driver vpl-gpu-rt ];
  };
  users.users.jellyfin.extraGroups = [ "video" "render" ];
}
