{ lib, pkgs, ... }:
let
  indexes = lib.range 0 9;
  runner = n: {
    name = "huitecoya-qzl-${toString n}";
    value = {
      enable = true;
      url = "https://github.com/Quetzalogic";
      name = "huitecoya-qzl-${toString n}";
      tokenFile =
        if n == 0 then
          "/var/lib/quetzalogic-runner/registration-token"
        else
          "/var/lib/quetzalogic-runner/promotion-token";
      tokenType = "registration";
      runnerGroup = "qzl-ci";
      user = "quetzalogic";
      group = "quetzalogic";
      replace = true;
      extraLabels = [
        "bun"
        "cargo"
        "docker"
        "qzl-runner-${toString n}"
      ];
      extraPackages = with pkgs; [
        bun
        nodejs_24
        rustc
        cargo
        rustfmt
        clippy
        cargo-nextest
        uv
        python3
        git
        curl
        jq
        gcc
        pkg-config
        openssl
        zlib
        ast-grep
        gnutar
        gzip
        unzip
        zip
        bash
        docker-client
        docker-buildx
      ];
      serviceOverrides = {
        Restart = lib.mkForce "always";
        RestartSec = 10;
        MemoryMax = "20G";
        CPUQuota = "400%";
        TasksMax = 4096;
        Slice = "quetzalogic-ci.slice";
        ReadWritePaths = [ "/var/lib/qzl-ci-docker-client/runner-${toString n}" ];
      };
    };
  };
  runnerEnvironment = n: {
    name = "github-runner-huitecoya-qzl-${toString n}";
    value.environment = {
      DOCKER_CONFIG = "/var/lib/qzl-ci-docker-client/runner-${toString n}";
      DOCKER_CONTEXT = "qzl-builder";
      PKG_CONFIG_PATH = "${pkgs.openssl.dev}/lib/pkgconfig:${pkgs.zlib.dev}/share/pkgconfig";
    };
  };
in
{
  users.groups.quetzalogic = { };
  users.users.quetzalogic = {
    isNormalUser = true;
    group = "quetzalogic";
    uid = 1003;
    home = "/home/quetzalogic";
    createHome = true;
    shell = "/run/current-system/sw/bin/bash";
    hashedPassword = "!";
    openssh.authorizedKeys.keys = [
      "ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIKCj7TqAKSQfch/OSJd4yET/aJ+ucbuGaICeIQy+sGpi hal-agent@quetzalogic"
    ];
  };
  services.github-runners = builtins.listToAttrs (map runner indexes);
  systemd.services = builtins.listToAttrs (map runnerEnvironment indexes);
  systemd.slices.quetzalogic-ci.sliceConfig = {
    MemoryAccounting = true;
    MemoryHigh = "56G";
    MemoryMax = "64G";
  };
}
