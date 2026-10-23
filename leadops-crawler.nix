# NixOS module for the isolated LeadOps Firecrawl boundary.
#
# The reviewed source tree is vendored beside this module, so the evaluated
# generation invokes a Nix-store snapshot rather than mutable host files. The
# PostgreSQL password remains only in /etc/leadops-crawler.env (root:root 0600).
{ pkgs, ... }:
let
  leadopsSource = builtins.path {
    path = ./leadops-crawler-src;
    name = "leadops-crawler-source";
  };
  composeFile = "${leadopsSource}/deploy/leadops-crawler/compose.yaml";
  project = "leadops-crawler";
  start = pkgs.writeShellApplication {
    name = "leadops-crawler-start";
    runtimeInputs = [
      pkgs.coreutils
      pkgs.curl
      pkgs.docker
      pkgs.gnugrep
      pkgs.jq
      pkgs.nftables
    ];
    text = ''
      set -euo pipefail

      compose() {
        docker compose --project-name ${project} --file ${composeFile} "$@"
      }

      test ! -L /etc/leadops-crawler.env
      test -f /etc/leadops-crawler.env
      test "$(stat --format='%u:%g:%a' /etc/leadops-crawler.env)" = "0:0:600"

      completed=0
      cleaning=0
      cleanup() {
        status="$1"
        if [ "$cleaning" -eq 1 ]; then
          exit "$status"
        fi
        cleaning=1
        trap - EXIT HUP INT TERM
        if [ "$completed" -ne 1 ]; then
          compose down || true
          nft destroy table inet leadops_crawler 2>/dev/null || true
        fi
        exit "$status"
      }
      trap 'cleanup "$?"' EXIT
      trap 'cleanup 129' HUP
      trap 'cleanup 130' INT
      trap 'cleanup 143' TERM

      # The Compose restart policy is deliberately `no`; nevertheless, clean a
      # stale project before creating bridges so no container can precede the
      # firewall transaction after operator intervention or a failed startup.
      compose down --remove-orphans || true
      nft destroy table inet leadops_crawler 2>/dev/null || true

      # `create` materializes fixed-address Docker bridges without starting an
      # egress-capable process. The firewall must load before `start`.
      compose config --quiet
      compose build
      compose create

      bridge_for() {
        local network_id interface
        network_id="$(docker network inspect --format '{{.Id}}' "${project}_$1")"
        interface="br-''${network_id:0:12}"
        test -d "/sys/class/net/$interface"
        printf '%s' "$interface"
      }

      api_control="$(bridge_for api-control)"
      api_egress="$(bridge_for api-egress)"
      api_state="$(bridge_for api-state)"
      playwright_control="$(bridge_for playwright-control)"
      playwright_egress="$(bridge_for playwright-egress)"
      crawler_egress="$(bridge_for crawler-egress)"
      rules="$(mktemp)"
      cleanup_with_rules() {
        status="$1"
        rm -f "$rules" || true
        cleanup "$status"
      }
      trap 'cleanup_with_rules "$?"' EXIT
      trap 'cleanup_with_rules 129' HUP
      trap 'cleanup_with_rules 130' INT
      trap 'cleanup_with_rules 143' TERM

      cat > "$rules" <<EOF
      destroy table inet leadops_crawler
      table inet leadops_crawler {
        chain input {
          type filter hook input priority -5; policy accept;
          ct state established,related accept
          iifname "$api_control" ip saddr 172.30.1.0/29 drop
          iifname "$api_egress" ip saddr 172.30.2.0/29 drop
          iifname "$api_state" ip saddr 172.30.3.0/29 drop
          iifname "$playwright_control" ip saddr 172.30.4.0/29 drop
          iifname "$playwright_egress" ip saddr 172.30.5.0/29 drop
          iifname "$crawler_egress" ip saddr 172.30.6.0/29 drop
        }
        chain forward {
          type filter hook forward priority -5; policy accept;
          ct state established,related accept
          iifname "$playwright_egress" ip saddr 172.30.5.3 ip daddr 172.30.5.2 tcp dport 3128 accept
          iifname "$playwright_egress" ip saddr 172.30.5.3 ip daddr 1.1.1.1 udp dport 53 accept
          iifname "$playwright_egress" ip saddr 172.30.5.3 ip daddr 8.8.8.8 udp dport 53 accept
          iifname "$playwright_egress" ip saddr 172.30.5.3 ip daddr { 1.1.1.1, 8.8.8.8 } tcp dport 53 accept
          iifname "$playwright_egress" ip saddr 172.30.5.3 drop
          iifname "$api_control" oifname "$api_control" ip saddr 172.30.1.2 ip daddr 172.30.1.3 ct state new drop
          iifname "$playwright_control" oifname "$playwright_control" ip saddr 172.30.4.2 ip daddr != 172.30.4.3 ct state new drop
        }
      }
      EOF

      # `destroy` plus the replacement are one nft transaction: if it fails,
      # the existing table remains intact. Containers are still stopped here.
      nft --check --file "$rules"
      nft --file "$rules"
      live_rules="$(nft list table inet leadops_crawler)"
      printf '%s\n' "$live_rules" | grep --fixed-strings -- 'type filter hook input priority filter - 5; policy accept;'
      printf '%s\n' "$live_rules" | grep --fixed-strings -- 'type filter hook forward priority filter - 5; policy accept;'
      for expected_rule in \
        "iifname \"$api_control\" ip saddr 172.30.1.0/29 drop" \
        "iifname \"$api_egress\" ip saddr 172.30.2.0/29 drop" \
        "iifname \"$api_state\" ip saddr 172.30.3.0/29 drop" \
        "iifname \"$playwright_control\" ip saddr 172.30.4.0/29 drop" \
        "iifname \"$playwright_egress\" ip saddr 172.30.5.0/29 drop" \
        "iifname \"$crawler_egress\" ip saddr 172.30.6.0/29 drop" \
        "iifname \"$playwright_egress\" ip saddr 172.30.5.3 ip daddr 172.30.5.2 tcp dport 3128 accept" \
        "iifname \"$playwright_egress\" ip saddr 172.30.5.3 ip daddr 1.1.1.1 udp dport 53 accept" \
        "iifname \"$playwright_egress\" ip saddr 172.30.5.3 ip daddr 8.8.8.8 udp dport 53 accept" \
        "iifname \"$playwright_egress\" ip saddr 172.30.5.3 ip daddr { 1.1.1.1, 8.8.8.8 } tcp dport 53 accept" \
        "iifname \"$playwright_egress\" ip saddr 172.30.5.3 drop" \
        "iifname \"$api_control\" oifname \"$api_control\" ip saddr 172.30.1.2 ip daddr 172.30.1.3 ct state new drop" \
        "iifname \"$playwright_control\" oifname \"$playwright_control\" ip saddr 172.30.4.2 ip daddr != 172.30.4.3 ct state new drop"; do
        printf '%s\n' "$live_rules" | grep --fixed-strings -- "$expected_rule"
      done

      wait_healthy() {
        service="$1"
        container="$(compose ps --all --quiet "$service")"
        test -n "$container"
        while :; do
          status="$(docker inspect --format '{{if .State.Health}}{{.State.Health.Status}}{{else}}none{{end}}' "$container")"
          if [ "$status" = healthy ]; then
            return
          fi
          if [ "$status" = unhealthy ] || [ "$SECONDS" -ge "$deadline" ]; then
            return 1
          fi
          sleep 1
        done
      }

      compose start redis rabbitmq nuq-postgres egress-proxy playwright-service playwright-bridge
      deadline=$((SECONDS + 90))
      for service in redis rabbitmq nuq-postgres egress-proxy playwright-bridge; do
        wait_healthy "$service"
      done

      # Do not start workers against a merely listening database: the image's
      # init SQL must have created the NuQ queue schema first.
      test "$(compose exec -T nuq-postgres psql -U leadops -d leadops_nuq -tAc "SELECT to_regclass('nuq.queue_scrape') IS NOT NULL")" = t

      compose start api
      wait_healthy api

      curl --fail --silent --show-error --max-time 45 --connect-timeout 5 \
        --header 'Content-Type: application/json' \
        --data '{"url":"https://example.com","formats":["markdown","html"]}' \
        http://172.30.1.3:3002/v1/scrape | jq --exit-status '
          (.success == true) and
          (.data | type == "object") and
          (.data.metadata | type == "object") and
          ((.data.metadata.statusCode | type) == "number") and
          (.data.metadata.statusCode >= 200 and .data.metadata.statusCode < 300) and
          (.data.markdown | type == "string" and length > 0) and
          (.data.html | type == "string" and length > 0)
        ' >/dev/null

      completed=1
      trap - EXIT HUP INT TERM
      rm -f "$rules"
    '';
  };
  stop = pkgs.writeShellApplication {
    name = "leadops-crawler-stop";
    runtimeInputs = [
      pkgs.docker
      pkgs.nftables
    ];
    text = ''
      set -eu
      docker compose --project-name ${project} --file ${composeFile} down
      nft destroy table inet leadops_crawler 2>/dev/null || true
    '';
  };
in
{
  virtualisation.docker.enable = true;

  systemd.services.leadops-crawler = {
    description = "LeadOps isolated Firecrawl crawler boundary";
    wantedBy = [ "multi-user.target" ];
    wants = [ "network-online.target" ];
    after = [
      "docker.service"
      "network-online.target"
    ];
    requires = [ "docker.service" ];
    partOf = [ "docker.service" ];
    serviceConfig = {
      Type = "oneshot";
      RemainAfterExit = true;
      WorkingDirectory = leadopsSource;
      EnvironmentFile = "/etc/leadops-crawler.env";
      ExecStart = "${start}/bin/leadops-crawler-start";
      ExecStop = "${stop}/bin/leadops-crawler-stop";
      ExecStopPost = "${stop}/bin/leadops-crawler-stop";
      TimeoutStartSec = "15min";
      TimeoutStopSec = "1min";
    };
  };

  systemd.services.leadops-crawler-api-proxy = {
    description = "Loopback ingress for the isolated LeadOps crawler API";
    wantedBy = [ "multi-user.target" ];
    bindsTo = [ "leadops-crawler.service" ];
    after = [ "leadops-crawler.service" ];
    serviceConfig = {
      ExecStart = "${pkgs.socat}/bin/socat TCP4-LISTEN:3302,bind=127.0.0.1,reuseaddr,fork TCP4:172.30.1.3:3002";
      Restart = "on-failure";
      RestartSec = 5;
      NoNewPrivileges = true;
      PrivateTmp = true;
    };
  };
}
