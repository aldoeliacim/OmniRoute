# Host services that ran on the old PVE box and are still load-bearing.
# Found by diffing the old host's enabled units against huitecoya.
#
# DELIBERATELY NOT MIGRATED (verified dead or superseded, not forgotten):
#   meliland-nat  - DNAT to 192.168.1.17, which no longer answers ping
#   chrony        - systemd-timesyncd is active and clock is synchronized
#   atop/sysstat  - VictoriaMetrics + node_exporter cover this now
#   ksmtuned      - KSM tuning for VM density; no VMs on this host yet
#   netfilter-persistent - firewall is declarative here
#   mnt-dionysus / mnt-dds-marketing - automounts for CTs that no longer exist
#   winbind       - AD integration; samba here is standalone
#   defunct       - unit had no ExecStart, was already broken
{ config, pkgs, lib, ... }:
{
  # ── ddclient ──────────────────────────────────────────────────────────────
  # LOAD-BEARING. chill.watch is an UNPROXIED A record pointing at the home
  # WAN IP (201.102.231.189) — deliberately not through the CF tunnel, so
  # Jellyfin video doesn't traverse CF's proxy. That record only stays correct
  # because ddclient pushes IP changes. Without it Chill dies silently at the
  # next ISP lease change, with no error anywhere.
  services.ddclient = {
    enable = true;
    protocol = "cloudflare";
    zone = "chill.watch";
    domains = [ "chill.watch" ];
    username = "token";
    passwordFile = "/etc/ddclient-token";   # seeded from the old host, not in git
    use = "web, web=checkip.amazonaws.com/";
    interval = "5min";
  };

  # ── samba ─────────────────────────────────────────────────────────────────
  # Real user-facing file shares; both pools exist natively here.
  services.samba = {
    enable = true;
    openFirewall = true;
    settings = {
      global = {
        "workgroup" = "WORKGROUP";
        "server string" = "huitecoya";
        "security" = "user";
        "hosts allow" = "192.168.1. 100.64.0. 127.0.0.1 localhost";
        "hosts deny" = "0.0.0.0/0";
      };
      chill = {
        "path" = "/chill";
        "read only" = "no";
        "valid users" = "chill";
      };
      Aldo = {
        "path" = "/cloud/Aldo";
        "read only" = "no";
        "valid users" = "aldo";
      };
    };
  };
  # The share's user didn't exist on huitecoya (verified: `id chill` failed).
  users.users.chill = {
    isSystemUser = true;
    group = "chill";
    description = "Samba access to /chill";
  };
  users.groups.chill = {};

  # ── disk health ───────────────────────────────────────────────────────────
  # 7 disks across 4 pools, one already-retired drive this year. Mails root,
  # which postfix below relays out to a real inbox.
  services.smartd = {
    enable = true;
    autodetect = true;
    notifications.mail = {
      enable = true;
      sender = "noreply@aldo.pw";
      recipient = "eliacim@aldo.pw";
    };
  };

  # ── outbound mail relay ───────────────────────────────────────────────────
  # Not for user mail (that's Stalwart on quetzalogic). This is the machine's
  # own alert path: smartd, rasdaemon and cron all mail root, and without a
  # relay those alerts rot in a local mailbox nobody reads — which would make
  # the disk/ECC monitoring above pointless. Same OCI relay the old host used
  # (:587; :25 is blocked outbound).
  services.postfix = {
    enable = true;
    settings.main = {
      # relayHost/relayPort were removed in this nixpkgs; the replacement is
      # settings.main.relayhost, which takes a list of host:port entries.
      relayhost = [ "[smtp.email.mx-queretaro-1.oci.oraclecloud.com]:587" ];
      inet_interfaces = "loopback-only";   # tightened: old host had "all"
      smtp_sasl_auth_enable = "yes";
      smtp_sasl_password_maps = "hash:/etc/postfix/sasl_passwd";
      smtp_sasl_security_options = "noanonymous";
      smtp_tls_security_level = "encrypt";
      sender_canonical_maps = "static:noreply@aldo.pw";
      smtp_generic_maps = "static:noreply@aldo.pw";
    };
  };
  environment.etc."aliases".text = ''
    root: eliacim@aldo.pw
  '';

  # `hash:` maps are Berkeley DB, not plaintext — postfix silently fails SASL
  # auth if only sasl_passwd exists without its compiled .db sibling.
  system.activationScripts.postfixSaslDb.text = ''
    if [ -f /etc/postfix/sasl_passwd ]; then
      chmod 600 /etc/postfix/sasl_passwd
      ${pkgs.postfix}/bin/postmap hash:/etc/postfix/sasl_passwd || true
      chmod 600 /etc/postfix/sasl_passwd.db 2>/dev/null || true
    fi
  '';

  # ── fail2ban ──────────────────────────────────────────────────────────────
  services.fail2ban = {
    enable = true;
    maxretry = 5;
    ignoreIP = [ "192.168.1.0/24" "100.64.0.0/10" "127.0.0.1/8" ];
  };

  # ── sensors ───────────────────────────────────────────────────────────────
  environment.systemPackages = [ pkgs.lm_sensors ];
}
