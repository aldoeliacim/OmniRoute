# observ (was CT103) — VictoriaMetrics + VictoriaLogs + vmagent, native.
# Ported from CT103; no nixpkgs module for the VM-family binaries so they
# stay as custom systemd units running the same prod binaries. Grafana IS
# packaged (services.grafana) — that piece goes fully native.
#
# DROPPED from the old scrape config: the `pve` job (pve-exporter polling
# Proxmox's own API) — there is no Proxmox anymore, nothing to poll. The
# `node` job's two static targets (pve, dionysus at their old LAN IPs) are
# replaced by scraping the host's own node_exporter (services.nix) at
# localhost — everything being scraped now runs ON this box.
_: {
  users = {
    users.victoriametrics = {
      isSystemUser = true;
      group = "victoriametrics";
    };

    groups.victoriametrics = { };
  };

  systemd.services.victoriametrics = {
    description = "VictoriaMetrics single-node TSDB";
    wantedBy = [ "multi-user.target" ];
    after = [ "network.target" ];
    serviceConfig = {
      User = "victoriametrics";
      Group = "victoriametrics";
      ExecStart = "/opt/observ/victoria-metrics-prod -storageDataPath=/var/lib/victoria-metrics -httpListenAddr=:8428 -retentionPeriod=12 -memory.allowedPercent=60";
      Restart = "on-failure";
      RestartSec = 5;
      LimitNOFILE = 65536;
    };
  };

  systemd.services.victorialogs = {
    description = "VictoriaLogs";
    wantedBy = [ "multi-user.target" ];
    after = [ "network.target" ];
    serviceConfig = {
      User = "victoriametrics";
      Group = "victoriametrics";
      ExecStart = "/opt/observ/victoria-logs-prod -storageDataPath=/var/lib/victoria-logs -httpListenAddr=:9428 -retentionPeriod=6";
      Restart = "on-failure";
      RestartSec = 5;
      LimitNOFILE = 65536;
    };
  };

  systemd.services.vmagent = {
    description = "vmagent — scrape homelab, push to local VM";
    wantedBy = [ "multi-user.target" ];
    after = [
      "network-online.target"
      "victoriametrics.service"
    ];
    wants = [ "network-online.target" ];
    serviceConfig = {
      User = "victoriametrics";
      Group = "victoriametrics";
      ExecStart = "/opt/observ/vmagent-prod -promscrape.config=/etc/victoriametrics/vmagent.yml -promscrape.configCheckInterval=60s -remoteWrite.url=http://127.0.0.1:8428/api/v1/write -remoteWrite.tmpDataPath=/var/lib/vmagent -remoteWrite.maxDiskUsagePerURL=2GB -httpListenAddr=:8429";
      Restart = "always";
      RestartSec = 5;
      LimitNOFILE = 65536;
    };
  };

  environment.etc."victoriametrics/vmagent.yml".text = ''
    # Ported from CT103, scrape targets rewritten: everything now runs on
    # this host, so job "node" hits node_exporter locally instead of the
    # old pve/dionysus LAN IPs. "pve" job dropped — no Proxmox left to poll.
    global:
      scrape_interval: 30s
      scrape_timeout: 10s
      external_labels:
        site: homelab

    scrape_configs:
      - job_name: node
        static_configs:
          - targets: ['127.0.0.1:9100']
            labels: {instance: huitecoya}

      - job_name: victorialogs
        static_configs:
          - targets: ['127.0.0.1:9428']
            labels: {instance: observ}

      - job_name: grafana
        static_configs:
          - targets: ['127.0.0.1:3000']
            labels: {instance: observ}
  '';

  services.grafana = {
    enable = true;
    settings.server = {
      http_port = 3000;
      http_addr = "127.0.0.1";
    };
    # NixOS 26.05+ requires an explicit key (no more silent default). Using
    # the OLD CT103 default verbatim (it never set its own — confirmed via
    # grafana.ini, no secret_key line) so the RESTORED DB's encrypted
    # datasource secrets still decrypt. A fresh random key would silently
    # break every saved datasource password.
    settings.security.secret_key = "$__file{/etc/observ-secrets/grafana-secret-key}";
  };

  # Content was seeded once by hand (CT103's original default key, so the
  # restored DB's encrypted secrets keep decrypting). `z` only fixes
  # ownership/mode on boot — never truncates, unlike tmpfiles type `f`.
  systemd.tmpfiles.rules = [ "z /etc/observ-secrets/grafana-secret-key 0400 grafana grafana -" ];
}
