# Ingress: cloudflared tunnel + nginx vhosts, ported from the old PVE host
# rootfs (micron /etc/cloudflared + /etc/nginx/sites-enabled). The tunnel
# "pve-homelab" (5361b254…) serves seerr/pay/studio/jfa/www.chill.watch,
# immich/hal/arena101.aldo.pw etc. Old flow: CF edge -> cloudflared -> local
# nginx :443 -> guest IPs. New flow: same, but nginx upstreams are LOCAL
# services (guests are native now).
#
# ponytail: vhost files are imported VERBATIM from /opt/migration/nginx with
# guest IPs rewritten to localhost by activation sed — declarativizing 8
# hand-grown vhosts into pure nix is a later cleanup, not a today blocker.
{ config, pkgs, lib, ... }:
{
  services.cloudflared = {
    enable = true;
    tunnels."5361b254-30ca-4d46-be56-d4003f64ee86" = {
      credentialsFile = "/etc/cloudflared/5361b254-30ca-4d46-be56-d4003f64ee86.json";
      default = "http_status:404";
    };
  };
  # The tunnel config.yml carries the full ingress list; point the unit at it
  # instead of re-declaring 20 hostnames in nix (they'd drift from the file).
  # DynamicUser=true (module default) means the service can't read
  # /root/.cloudflared — so it must use systemd's LoadCredential staging
  # (%d expands to the runtime credentials dir) INSTEAD of config.yml's own
  # `credentials-file:` line, which points at the unreadable /root path and
  # is stripped out below.
  systemd.services."cloudflared-tunnel-5361b254-30ca-4d46-be56-d4003f64ee86".serviceConfig.ExecStart =
    lib.mkForce "${pkgs.cloudflared}/bin/cloudflared tunnel --config /etc/cloudflared/config-noCredsLine.yml --credentials-file %d/credentials.json --no-autoupdate run";

  services.nginx = {
    enable = true;
    recommendedProxySettings = true;
    recommendedTlsSettings = true;
    clientMaxBodySize = "20g";      # chill-studio uploads
    appendHttpConfig = ''
      include /etc/nginx-migrated/conf.d/*.conf;
      include /etc/nginx-migrated/sites-enabled/*;
    '';
  };
  networking.firewall.allowedTCPPorts = [ 80 443 ];

  # Activation: place migrated vhosts where nginx includes them, with old
  # guest addresses rewritten to their new local homes. The old sites-enabled
  # entries are SYMLINKS to an absolute /etc/nginx/sites-available path that
  # doesn't exist on this box — resolve each by BASENAME against our copy of
  # sites-available instead of trying to dereference the live filesystem.
  #
  # cloudflared: strip config.yml's own `credentials-file:` line — the unit
  # supplies it via --credentials-file (systemd LoadCredential), and a stale
  # line pointing at unreadable /root would only confuse things.
  system.activationScripts.nginxMigrated.text = ''
    rm -rf /etc/nginx-migrated
    mkdir -p /etc/nginx-migrated/sites-enabled /etc/nginx-migrated/snippets /etc/nginx-migrated/conf.d
    cp /opt/migration/nginx/conf.d/*.conf /etc/nginx-migrated/conf.d/ 2>/dev/null || true
    for f in /opt/migration/nginx/sites-enabled/*; do
      b=$(basename "$f")
      if [ -L "$f" ] && [ -e "/opt/migration/nginx/sites-available/$b" ]; then
        cp "/opt/migration/nginx/sites-available/$b" "/etc/nginx-migrated/sites-enabled/$b"
      elif [ -f "$f" ]; then
        cp "$f" "/etc/nginx-migrated/sites-enabled/$b"
      fi
    done
    cp -r /opt/migration/nginx/snippets/. /etc/nginx-migrated/snippets/ 2>/dev/null || true
    ${pkgs.gnused}/bin/sed -i \
      -e 's|192\.168\.1\.3:|127.0.0.1:|g' \
      -e 's|192\.168\.1\.2:|127.0.0.1:|g' \
      -e 's|/etc/nginx/snippets/|/etc/nginx-migrated/snippets/|g' \
      /etc/nginx-migrated/sites-enabled/* /etc/nginx-migrated/snippets/* 2>/dev/null || true

    # arena101 bound :8080 on the OLD host, where qbittorrent lived in a
    # SEPARATE container netns so they never collided. Native on one box they
    # do — and the arena101 vhost was live-serving qBittorrent's WebUI to the
    # public internet. arena101 moves to :8095 (see arena101.nix).
    ${pkgs.gnused}/bin/sed -i \
      -e '/server_name arena101/,/^}/ s|proxy_pass http://127\.0\.0\.1:8080;|proxy_pass http://127.0.0.1:8095;|' \
      /etc/nginx-migrated/sites-enabled/* 2>/dev/null || true

    ${pkgs.gnused}/bin/sed '/^credentials-file:/d' /etc/cloudflared/config.yml \
      > /etc/cloudflared/config-noCredsLine.yml
  '';

  # jfa-go writes a config backup INTO its own config dir on every start —
  # that dir must stay writable by the service, not root-owned 755.
  systemd.tmpfiles.rules = [
    "d /etc/jfa-go 0750 jfa-go jfa-go -"
  ];

}
