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
  systemd.services."cloudflared-tunnel-5361b254-30ca-4d46-be56-d4003f64ee86".serviceConfig.ExecStart =
    lib.mkForce "${pkgs.cloudflared}/bin/cloudflared tunnel --config /etc/cloudflared/config.yml --no-autoupdate run";

  services.nginx = {
    enable = true;
    recommendedProxySettings = true;
    recommendedTlsSettings = true;
    clientMaxBodySize = "20g";      # chill-studio uploads
    appendHttpConfig = ''
      include /etc/nginx-migrated/sites-enabled/*;
    '';
  };
  networking.firewall.allowedTCPPorts = [ 80 443 ];

  # Activation: place migrated vhosts where nginx includes them, with old
  # guest addresses rewritten to their new local homes. `-L` on the copy:
  # the old sites-enabled entries are SYMLINKS into sites-available (which
  # doesn't exist here) — dereference them so nginx gets real files.
  system.activationScripts.nginxMigrated.text = ''
    rm -rf /etc/nginx-migrated
    mkdir -p /etc/nginx-migrated
    cp -rL /opt/migration/nginx/sites-enabled /etc/nginx-migrated/ 2>/dev/null || true
    cp -r  /opt/migration/nginx/snippets      /etc/nginx-migrated/ 2>/dev/null || true
    ${pkgs.gnused}/bin/sed -i \
      -e 's|192\.168\.1\.3:|127.0.0.1:|g' \
      -e 's|192\.168\.1\.2:|127.0.0.1:|g' \
      -e 's|/etc/nginx/snippets/|/etc/nginx-migrated/snippets/|g' \
      /etc/nginx-migrated/sites-enabled/* /etc/nginx-migrated/snippets/* 2>/dev/null || true
  '';

  # cloudflared: /root/.cloudflared is NOT nix-managed and gets wiped/ignored
  # across activations — the credentials file must be placed by an
  # activation script (persistent, idempotent) not a one-off manual copy.
  system.activationScripts.cloudflaredCreds.text = ''
    mkdir -p /root/.cloudflared
    cp -a /etc/cloudflared/5361b254-30ca-4d46-be56-d4003f64ee86.json /root/.cloudflared/ 2>/dev/null || true
  '';

  # jfa-go writes a config backup INTO its own config dir on every start —
  # that dir must stay writable by the service, not root-owned 755.
  systemd.tmpfiles.rules = [
    "d /etc/jfa-go 0750 jfa-go jfa-go -"
  ];

}
