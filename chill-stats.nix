# chill-stats — Jellyfin dashboard proxy API, hal.aldo.pw/chill/api/.
# Pure Node stdlib (http only), zero deps — no venv/npm needed at all.
{ pkgs, ... }: {
  environment.systemPackages = [ pkgs.nodejs ];

  systemd.services.chill-stats = {
    description = "Chill Stats API — Jellyfin dashboard proxy";
    after = [
      "network.target"
      "jellyfin.service"
    ];
    wants = [ "jellyfin.service" ];
    wantedBy = [ "multi-user.target" ];
    environment = {
      PORT = "8190";
      # JELLYFIN_API_KEY set via EnvironmentFile below, not hardcoded —
      # the original script had it inline as a literal fallback default.
    };
    serviceConfig = {
      EnvironmentFile = "/etc/chill-stats.env";
      ExecStart = "${pkgs.nodejs}/bin/node /opt/hal/chill-stats/api.js";
      Restart = "always";
      RestartSec = 5;
      DynamicUser = true;
    };
  };
}
