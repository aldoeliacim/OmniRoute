# jfa-go — Jellyfin invite/account portal for chill.watch. Part of the Chill
# media stack (sits in front of jellyfin.service). Payload in /opt, ported from
# CT102. The retro-station gaming stack and the whisper-arc voice service that
# used to share this file were only here by CT102-porting accident and have been
# split out into retro-station.nix and hal-voice.nix respectively — this file is
# Chill-only now.
_: {
  # ── jfa-go: Arch binary under nix-ld (runs, verified). ──────────────────
  # ponytail: foreign binary; package with buildGoModule when it breaks.
  users = {
    users.jfa-go = {
      isSystemUser = true;
      group = "jfa-go";
      home = "/var/lib/jfa-go";
    };

    groups.jfa-go = { };
  };
  systemd.services.jfa-go = {
    wantedBy = [ "multi-user.target" ];
    after = [
      "network.target"
      "jellyfin.service"
    ];
    serviceConfig = {
      User = "jfa-go";
      WorkingDirectory = "/var/lib/jfa-go";
      ExecStart = "/opt/jfa-go/jfa-go --config /etc/jfa-go/config.ini --data /var/lib/jfa-go";
      Restart = "on-failure";
    };
  };
}
